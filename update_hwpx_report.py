#!/usr/bin/env python3
"""Refresh the chapter 3 HWPX report with occurrence-based semantic recount data."""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import html
import json
import shutil
import subprocess
import tempfile
import unicodedata
import zipfile
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as ET


ROOT = Path(__file__).resolve().parent
DATA_JS = ROOT / "docs" / "semantic_recount_data.js"


def load_recount(path: Path = DATA_JS) -> dict:
    source = path.read_text(encoding="utf-8")
    payload = source.split("=", 1)[1].strip().rstrip(";")
    data = json.loads(payload)
    textbook = data["corpora"]["교과서"]
    ncs = data["corpora"]["NCS"]
    assert (textbook["total"], textbook["grades"]["1"], textbook["grades"]["2"], textbook["grades"]["3"]) == (1293, 705, 468, 120)
    assert (ncs["total"], ncs["graded"], ncs["grades"]["1"], ncs["grades"]["2"], ncs["grades"]["3"], ncs["grades"]["unpaged"]) == (12875, 12062, 4869, 4713, 2480, 813)
    return data


def normalized_match(directory: Path, expected_name: str) -> Path:
    wanted = unicodedata.normalize("NFC", expected_name)
    matches = [path for path in directory.iterdir() if unicodedata.normalize("NFC", path.name) == wanted]
    if len(matches) != 1:
        raise FileNotFoundError(f"Expected one file named {expected_name!r}, found {len(matches)}")
    return matches[0]


# 원본 교정본 파일명에는 검토자 실명이 들어 있어 공개 저장소의 소스에 적지 않는다.
# 실명 자리를 `*` 로 두고 data/ 에서 유일한 일치를 찾는다(파생본 이름도 그 파일에서 만든다).
FEEDBACK_SOURCE_PATTERN = "교정-교정-반도체 교재_피드백(0905)_*_수정0906_2.hwpx"
FEEDBACK_SOURCE_TAG = "수정0906_2"


def normalized_glob(directory: Path, pattern: str) -> Path:
    wanted = unicodedata.normalize("NFC", pattern)
    matches = [
        path for path in directory.iterdir()
        if fnmatch.fnmatchcase(unicodedata.normalize("NFC", path.name), wanted)
    ]
    if len(matches) != 1:
        raise FileNotFoundError(f"Expected one file matching {pattern!r}, found {len(matches)}")
    return matches[0]


def feedback_variant(source: Path, tag: str) -> Path:
    """Name a derivative of the feedback source by swapping its trailing tag."""
    name = unicodedata.normalize("NFC", source.name)
    if FEEDBACK_SOURCE_TAG not in name:
        raise ValueError(f"{source.name!r} does not carry {FEEDBACK_SOURCE_TAG!r}")
    return source.with_name(name.replace(FEEDBACK_SOURCE_TAG, tag))


def paragraph_text(paragraph: ET.Element) -> str:
    return "".join(
        node.text or "" for node in paragraph.iter() if node.tag.endswith("}t")
    ).strip()


def parse_xml_preserving_namespaces(xml_bytes: bytes) -> ET.Element:
    seen = set()
    for _, namespace in ET.iterparse(BytesIO(xml_bytes), events=("start-ns",)):
        prefix, uri = namespace
        # ElementTree reserves ns0/ns1/... for its own generated prefixes.
        # Existing generated HWPX packages may legitimately contain them.
        if prefix and prefix.startswith("ns") and prefix[2:].isdigit():
            continue
        if (prefix, uri) not in seen:
            ET.register_namespace(prefix or "", uri)
            seen.add((prefix, uri))
    return ET.fromstring(xml_bytes)


class ReportEditor:
    def __init__(self, xml_bytes: bytes):
        self.root = parse_xml_preserving_namespaces(xml_bytes)
        self.paragraphs = []
        for paragraph in (node for node in self.root.iter() if node.tag.endswith("}p")):
            if paragraph_text(paragraph):
                self.paragraphs.append(paragraph)
        if len(self.paragraphs) < 864:
            raise ValueError("The source report layout is not the expected 0906_2 revision")

    def set(self, index: int, text: str, expected_prefix: str | None = None) -> None:
        paragraph = self.paragraphs[index - 1]
        old = paragraph_text(paragraph)
        if expected_prefix and not old.startswith(expected_prefix):
            raise ValueError(f"Paragraph {index} starts with {old[:80]!r}, expected {expected_prefix!r}")
        nodes = [node for node in paragraph.iter() if node.tag.endswith("}t")]
        if not nodes:
            raise ValueError(f"Paragraph {index} has no text node")
        nodes[0].text = text
        for node in nodes[1:]:
            node.text = None

    def serialize(self) -> bytes:
        return ET.tostring(self.root, encoding="utf-8", xml_declaration=True)


def keyword_map(data: dict, corpus: str) -> dict[str, dict]:
    return {item["name"]: item["corpora"][corpus] for item in data["keywords"]}


def grade_feature(item: dict) -> str:
    grades = item["grades"]
    value = f"등급 1·2·3: {grades['1']}·{grades['2']}·{grades['3']}건"
    if grades["unpaged"]:
        value += f"(미분류 {grades['unpaged']}건)"
    return value


TEXTBOOK_INTERPRETATION = {
    "안전": "빈도는 높지만 일반적 주의와 기술적 안전 표현도 포함됨",
    "보호구": "보호구 종류·착용뿐 아니라 선택 기준과 한계 교육이 필요함",
    "위험": "위험 확인에서 평가·감소 조치까지 연결하는 설명이 필요함",
    "화학물질": "확장표현 반영으로 증가했으나 노출·독성 교육 보완이 필요함",
    "진동": "장비 특성과 작업자 노출·건강 영향을 구분해 설명할 필요가 있음",
    "보건": "건강·위생의 구체표현을 포함하며 직업건강 맥락 확인이 필요함",
    "누출": "화학물질·가스 누출 예방과 비상대응 교육 강화가 필요함",
    "방사선": "등급 3이 23건으로 구체적 조치가 상대적으로 많이 확인됨",
    "먼지": "청정도 관리와 작업자 분진 노출을 구분할 필요가 있음",
    "안전보건": "52건 모두 등급 2로 구체적 실행 절차 보완이 필요함",
    "부상": "상해·화상 등 구체표현이 포함되어 기존 검색보다 범위가 넓음",
    "중독": "급성중독뿐 아니라 만성노출·직업병과 연계할 필요가 있음",
    "작업환경": "유사표현을 포함해 검출되었으나 체계적 관리 교육은 부족함",
    "소음": "노출·청력손실·예방 대책을 작업자 건강과 연결할 필요가 있음",
    "유해인자": "유해요인·유해요소를 포함해 검출 범위를 현실화함",
    "인화": "인화성·가연성 물질의 안전한 취급 교육이 필요함",
    "PSM": "13건 모두 등급 1로 공정안전관리 맥락 보완이 필요함",
    "화재": "점화원 관리, 초기 대응과 대피 교육 강화가 필요함",
    "폭발": "원인·예방·비상대응을 연결하는 구체적 설명이 필요함",
    "질병": "건수는 적으나 등급 3이 6건으로 구체적 건강영향이 일부 확인됨",
    "분진": "공정·유지보수 중 작업자 노출 교육이 부족함",
    "감전": "전원 차단과 LOTO 등 예방조치 교육 보완이 필요함",
}


NCS_INTERPRETATION = {
    "안전": "가장 많이 검출되지만 등급 1·2가 중심임",
    "화학물질": "유사표현을 포함해 반도체의 화학물질 사용 특성이 뚜렷함",
    "위험": "형식적 언급인 등급 2가 가장 많아 실행 절차 보완이 필요함",
    "보호구": "등급 3이 437건으로 구체적 교육이 비교적 많이 확인됨",
    "누출": "가스·화학물질 사고 예방과 비상대응의 핵심 항목임",
    "인화": "가연성 등 확장표현이 반영되어 실제 위험 문맥이 늘어남",
    "MSDS": "SDS 등 유사표현을 포함하며 등급 2 비중이 가장 큼",
    "폭발": "등급 2 중심으로 원인·점화원·대응 절차 보완이 필요함",
    "진동": "장비 특성 문맥과 작업자 노출 문맥을 구분해야 함",
    "화재": "등급 2·3이 많지만 초기대응·대피의 체계화가 필요함",
    "방사선": "검사·이온주입 장비의 노출 예방과 연결할 필요가 있음",
    "보건": "건강·위생 구체표현을 포함하며 직업건강 맥락 검토가 필요함",
    "작업환경": "유사표현 반영으로 늘었으나 노출평가 교육은 여전히 제한적임",
}


def refresh_text(editor: ReportEditor, data: dict) -> None:
    textbook = data["corpora"]["교과서"]
    ncs = data["corpora"]["NCS"]
    tk = keyword_map(data, "교과서")
    nk = keyword_map(data, "NCS")

    replacements = {
        431: "본 연구에서는 반도체고등학교 반도체 교과서 9권(총 2,055쪽)을 대상으로 30개 안전보건 키워드를 분석하였다. 키워드와 의미가 같은 표현 및 구체적인 보호구 명칭 등을 포함해 검색하고 문맥을 검토했으며, 분석 결과의 분류 기준은 페이지 수가 아니라 확인된 키워드 출현건수이다.",
        433: "키워드 분석 결과 30개 중 26개 키워드에서 총 1,293건이 검출되었고 4개 키워드는 검출되지 않았다. ‘안전’ 380건, ‘보호구’ 130건, ‘위험’ 101건, ‘화학물질’ 82건, ‘진동’ 67건 순으로 많았다. 정확표현뿐 아니라 의미가 같은 표현과 구체표현을 포함하면서 보호구·화학물질·보건 관련 검출 범위가 확대되었다. 다만 높은 출현 빈도가 곧 구체적인 예방교육을 뜻하지 않으므로 등급 1~3의 내용 수준을 함께 보아야 한다.",
        434: "건강영향 관련 키워드는 ‘보건’ 65건, ‘중독’ 32건, ‘작업환경’ 28건, ‘유해인자’ 20건, ‘질병’ 11건으로 확인되었다. 기존 정확 키워드 검색에서 누락되었던 ‘작업 환경’, ‘유해요인’, ‘질환’, ‘건강·위생’ 등의 의미상 동일·구체표현이 반영된 결과다. 그러나 ‘직업병’은 여전히 0건이어서 장기 노출과 직업성 질환 예방교육의 공백은 남아 있다.",
        435: "재해 관련해서는 ‘끼임’ 3건이 새로 확인되었으나 ‘추락’은 0건이었다. 화학물질 정보전달에서는 ‘MSDS’가 SDS 등 유사표현으로 2건 검출되었지만 ‘물질안전보건자료’는 0건이었다. 따라서 기계·추락 사고, GHS·SDS 활용, 응급조치와 안전한 취급을 실제 행동으로 연결하는 교육은 계속 보완해야 한다.",
        436: "종합하면, 출현건수 확장 재검색으로 기존에 없다고 보았던 작업환경·유해인자·끼임·MSDS가 확인되어 미검출 키워드는 8개에서 4개(추락, 공정안전관리, 직업병, 물질안전보건자료)로 줄었다. 그러나 등급 분석에서 구체적 대책의 비중은 9.3%에 그쳐, 용어의 증가를 교육의 충실도로 그대로 해석해서는 안 된다. 사고사례 역시 원문 확인상 『반도체 인프라 일반』 p.155의 TMAH 노출 사망 주의문 1건뿐이어서 원인·경과·예방대책을 갖춘 사례 학습은 여전히 부족하다.",
        540: "본 연구에서는 9권을 반도체 개발, 제조, 장비, 재료·인프라의 네 분야로 분류하였다. 표 8은 페이지가 아니라 각 분야에서 확인된 키워드 출현건수와 그 출현마다 부여한 등급 1~3의 분포를 제시한다.",
        542: "반도체 개발 분야 3권에서는 총 142건이 확인되어 전체 출현건수의 11.0%를 차지했다. 등급 1은 120건, 등급 2는 22건, 등급 3은 0건으로, 구체적인 예방대책 수준의 내용은 확인되지 않았다.",
        543: "개발 분야도 전기·전자 실습, 납땜, 시험장비 사용, 장시간 컴퓨터 작업과 향후 제조현장 연계를 고려해 전기안전, 인간공학, 실습실 안전과 산업안전보건의 기본 개념을 포함할 필요가 있다.",
        545: "반도체 제조 분야 4권에서는 총 345건(26.7%)이 확인되었다. 등급 1은 287건, 등급 2는 54건, 등급 3은 4건으로 등급 1이 83.2%를 차지했다. 공정기초·포토에칭·박막확산·조립검사는 화학물질, 고온, 특수가스, 전기, 방사선과 자동화장비의 위험을 기술교육과 함께 다뤄야 한다.",
        546: "확장검색에서 작업환경·유해인자·MSDS 관련 표현이 일부 확인되었지만 제조 분야의 구체적 대책은 4건뿐이다. 포토·식각의 산·알칼리와 유기용제, 박막·확산의 특수가스와 고온설비, 조립·검사의 기계·엑스선 위험을 예방조치와 함께 설명할 필요가 있다.",
        548: "반도체 장비 분야 1권에서는 총 291건(22.5%)이 확인되었다. 등급 1은 134건, 등급 2는 126건, 등급 3은 31건으로, 개발·제조보다 구체적 대책의 비중이 높지만 전체의 10.7%에 머물렀다.",
        549: "장비 분야에서는 전기·기계·압력·진공·고온·화학물질과 함께 LOTO, 인터로크, 작업허가, 잔류에너지 확인과 유지보수 전후 안전점검을 핵심적으로 교육해야 한다. ‘끼임’은 확장표현으로 3건 확인되었으나 ‘추락’은 여전히 검출되지 않았다.",
        551: "반도체 재료·인프라 분야 1권에서는 총 515건(39.8%)으로 네 분야 중 가장 많았다. 등급 1은 164건, 등급 2는 266건, 등급 3은 85건이며, 등급 2·3이 351건(68.2%)으로 다른 분야보다 구체성이 높았다.",
        552: "재료·인프라 분야는 GHS, MSDS·SDS, 화학물질 저장·이송, 특수가스 관리, 누출·화재·폭발·질식 예방과 비상대응을 체계화해야 한다. 확장검색으로 MSDS 2건, 작업환경 28건, 유해인자 20건이 확인되었지만 물질안전보건자료와 직업병은 여전히 0건이다.",
        554: "표 8. 반도체고등학교 반도체 교과서의 분야별 안전보건 키워드 출현건수와 등급 분포",
        558: "출현 건수",
        559: "출현 비율(%) / 등급 1·2·3(건)",
        563: "142",
        564: "11.0% / 120·22·0",
        568: "345",
        569: "26.7% / 287·54·4",
        573: "291",
        574: "22.5% / 134·126·31",
        578: "515",
        579: "39.8% / 164·266·85",
        582: "1,293",
        583: "100.0% / 705·468·120",
        585: "본 연구에서는 각 키워드 출현 문맥의 안전보건 내용 수준을 등급 1(미흡·없음), 등급 2(형식적 언급), 등급 3(구체적 대책)으로 통일해 분석하였다. 분류 단위와 비율의 분모는 페이지가 아니라 검토가 끝난 개별 출현건수이다.",
        586: "등급 1은 키워드가 나타나지만 작업자 안전보건과 직접 연결되지 않거나 기술·품질 설명에 머물러 교육내용으로 미흡한 경우이다.",
        587: "등급 2는 위험이나 주의, 보호구 필요성 등을 언급하지만 위험요인·예방절차·대응방법을 구체적으로 제시하지 않은 형식적 수준이다.",
        588: "등급 3은 위험요인, 건강영향, 보호조치, 작업절차, 응급조치 또는 비상대응을 구체적으로 제시해 실제 예방행동으로 연결할 수 있는 수준이다.",
        589: "분석 결과 30개 키워드의 총 1,293건 가운데 등급 1은 705건, 등급 2는 468건, 등급 3은 120건이었다. 같은 페이지에 여러 키워드가 나타나더라도 각 출현을 한 건으로 집계했으며, 아래 비율도 1,293건을 분모로 계산하였다.",
        590: "출현건수 기준을 사용함으로써 한 페이지에 여러 키워드가 반복되는 경우에도 페이지 수와 건수를 섞지 않고, 각 문맥의 내용 수준을 직접 비교할 수 있다.",
        591: "첫째, 등급 1은 705건(54.5%)으로 가장 많았다. 기술·품질 설명에 부수적으로 나타나거나 안전보건교육 내용으로 보기 어려운 출현이 절반을 넘었다.",
        592: "등급 비율은 페이지 수가 아니라 등급 1~3이 부여된 전체 출현건수 1,293건을 기준으로 산정하였다.",
        593: "교과서의 총 페이지 수는 자료 범위를 설명하는 참고정보이며 등급 구성비의 분모로 사용하지 않았다.",
        594: "둘째, 등급 2는 468건(36.2%)이었다. 위험·주의·보호구 등 기본 표현은 있으나 구체적 예방행동으로 연결되지 않은 형식적 언급이 주를 이뤘다.",
        595: "셋째, 등급 3은 120건(9.3%)이었다. 실제 예방조치와 작업방법을 제시한 출현은 10건 중 1건에도 미치지 않아, 용어의 빈도와 별개로 실천 중심 교육이 부족함을 보여 준다.",
        596: "등급 2와 등급 3을 합한 형식적 언급 이상은 588건(45.5%)이지만, 이 가운데 구체적 대책은 120건뿐이다. 따라서 교과서는 ‘무엇이 위험한가’를 넘어 ‘위험할 때 무엇을 해야 하는가’를 설명하는 내용을 확대해야 한다.",
        598: "표 9. 반도체 교과서의 안전보건 키워드 출현건수 기준 등급별 분석 결과",
        601: "출현 건수",
        602: "전체 1,293건 대비 비율",
        603: "분모: 등급 판정 출현건수 1,293건",
        606: "미흡·없음",
        607: "705건",
        608: "54.5%",
        609: "기술·품질 문맥 또는 안전보건교육으로 미흡한 언급이 과반",
        611: "형식적 언급",
        612: "468건",
        613: "36.2%",
        614: "주의·위험을 알리지만 구체적인 예방절차는 부족",
        616: "구체적 대책",
        617: "120건",
        618: "9.3%",
        619: "보호조치·작업절차·응급대응 등 행동 가능한 내용",
        620: "합계",
        621: "등급 판정 출현건수",
        622: "1,293건",
        623: "100.0%",
        624: "페이지 수가 아닌 개별 출현건수 기준",
        625: "그림 2. 반도체 교과서 안전보건 등급별 출현건수 분포(총 1,293건)",
        626: "주: 등급 1=미흡·없음, 등급 2=형식적 언급, 등급 3=구체적 대책.",
        628: "반도체고등학교 교과서 9권에서 30개 키워드를 의미 확장 검색한 결과, 26개 키워드에서 총 1,293건이 확인되었다. 등급 1은 705건(54.5%), 등급 2는 468건(36.2%), 등급 3은 120건(9.3%)으로 구체적 대책의 비중이 가장 낮았다.",
        629: "모든 비율은 페이지가 아니라 출현건수를 분모로 계산했으며, 한 페이지의 반복 출현도 각 문맥의 등급에 따라 개별 집계하였다.",
        630: "미검출 키워드는 추락, 공정안전관리, 직업병, 물질안전보건자료 4개였다. 확장검색으로 작업환경·유해인자·끼임·MSDS 관련 표현이 새로 확인되었지만, 사고사례는 TMAH 노출 사망 주의문 1건뿐이어서 사고·질병의 원인과 예방대책을 연결하는 사례교육은 여전히 부족하다.",
        631: "향후 교과서는 분야별 기술교육과 안전보건교육을 분리하기보다 ‘위험요인–노출 또는 사고 발생 과정–건강영향–예방대책–비상대응’ 구조로 통합하고, 화학물질·SDS, 작업환경, 직업병, LOTO, 보호구와 주요 사고유형을 실제 사례와 함께 보강할 필요가 있다.",
        633: "NCS 반도체 학습모듈 86종에서 구축된 89개 Markdown 분석문서를 대상으로 30개 안전보건 키워드의 정확표현·의미상 동일표현·구체표현을 검색하고 문맥을 검토하였다. 총 출현건수는 12,875건이며, 분류 기준은 페이지가 아니라 개별 키워드 출현건수이다. 원문 페이지를 확인할 수 있는 12,062건에는 등급 1~3을 부여했고 페이지 미확인 813건은 등급 비율에서 제외하였다.",
        635: "새 의미 확장 검색에서는 30개 키워드 모두에서 총 12,875건이 검출되었다. ‘안전’ 4,259건, ‘화학물질’ 1,522건, ‘위험’ 1,393건, ‘보호구’ 1,230건 순으로 많아 이 네 항목이 전체의 65.3%를 차지했다.",
        636: "기존의 정확 키워드 검색뿐 아니라 ‘화학 물질’, 가연성, PPE·보호장갑, SDS, 건강·위생 등 의미가 같은 표현과 구체적인 하위표현을 포함해 실제 안전보건 문맥의 누락을 줄였다. 품질·기능·성능 등 안전보건과 무관한 문맥은 제외했다.",
        637: "‘안전’은 4,259건으로 가장 많았고 등급 1은 1,781건, 등급 2는 1,399건, 등급 3은 752건이었다. 페이지 미확인 327건을 제외하면 등급 1이 가장 많아, 단어 빈도에 비해 구체적인 예방행동 교육은 제한적이었다.",
        638: "사고 관련 키워드는 ‘위험’ 1,393건, ‘누출’ 639건, ‘인화’ 582건, ‘폭발’ 393건, ‘화재’ 323건, ‘감전’ 75건, ‘끼임’ 67건, ‘추락’ 2건 순이었다. 반도체산업의 화학물질·특수가스 위험은 많이 나타났지만 추락 등 일부 재해유형은 매우 적었다.",
        639: "사고 관련 출현도 상당수는 위험 존재나 일반적 주의에 머물렀다. 위험성평가, 차단·격리, 점검방법과 비상대응을 연결하는 실천형 학습 구조를 강화할 필요가 있다.",
        640: "화학물질 관련 키워드는 ‘화학물질’ 1,522건, ‘MSDS’ 479건, ‘물질안전보건자료’ 164건이었다. ‘MSDS’와 ‘물질안전보건자료’를 합하면 643건이며, 명칭 확인을 넘어 노출경로, 만성 건강영향, 안전한 취급과 응급조치로 연결하는 교육이 필요하다.",
        641: "건강영향 관련 키워드는 ‘보건’ 196건, ‘작업환경’ 191건, ‘방사선’ 214건, ‘먼지’ 150건, ‘소음’ 94건, ‘유해인자’ 53건, ‘중독’ 54건이었다. 반면 ‘질병’ 19건과 ‘직업병’ 5건은 매우 적어 장기 노출과 직업성 질환 예방교육의 공백이 뚜렷했다.",
        642: "‘보호구’는 1,230건이며 등급 1 365건, 등급 2 335건, 등급 3 437건, 페이지 미확인 93건이었다. 등급 판정 건수 가운데 등급 3이 가장 많아 구체성이 비교적 높지만, 위험요인별 선택·착용·관리와 보호구의 한계까지 설명해야 한다.",
        643: "‘작업환경’은 191건(등급 1·2·3 90·47·39건, 미분류 15건), ‘중독’은 54건(9·32·13건)이었다. 두 항목 모두 절대량과 구체적 대책의 비중을 함께 보아야 한다.",
        644: "확장검색으로 관련 표현의 누락은 줄었지만, 검출건수 증가를 곧바로 교육 수준 향상으로 해석하지 않고 각 출현 문맥의 등급과 내용을 함께 평가하였다.",
        645: "제도·관리체계 관련 키워드는 ‘산업안전보건법’ 47건, ‘PSM’ 8건, ‘공정안전관리’ 7건이었다. ‘공정안전관리’는 등급 3이 5건으로 상대적으로 구체적이지만 절대 빈도는 매우 적어 법적 책임, 노동자의 권리·의무와 공정안전관리 체계를 보강할 필요가 있다.",
        647: "표 10. NCS 반도체 교과서의 안전보건 주요 키워드 출현건수 분석 결과(총 12,875건)",
        648: "주: 상위 13개 키워드를 출현건수 순으로 제시했으며, 등급은 페이지 확인이 가능한 출현에 부여하였다.",
        705: "2) 반도체 분야별 키워드 분석",
        707: "반도체 개발 분야 32개 분석문서에서는 총 1,247건(전체의 9.7%)이 확인되었다. 페이지 확인 1,174건의 등급 분포는 1·2·3이 579·349·246건(49.3·29.7·21.0%)이며, 페이지 미확인은 73건이다.",
        708: "회로설계·아키텍처·레이아웃 등 이론 중심 자료에서도 안전보건 출현이 확인되었으나 네 분야 중 절대량이 가장 적었다. 전기·전자 실습, VDT 작업과 클린룸 연계 위험을 독립적인 교육요소로 포함할 필요가 있다.",
        709: "개발 분야는 등급 1 비중이 가장 높지만 등급 3도 246건 확인되었다. 따라서 안전보건의 구조적 공백을 보완하면서 확인된 구체 사례를 다른 개발 자료로 확산하는 접근이 필요하다.",
        710: "개발 분야는 전체 출현건수 비중이 9.7%로 가장 낮아 안전보건교육의 양적 보완이 우선적인 영역이다.",
        712: "반도체 제조 분야 14개 분석문서에서는 총 1,665건(12.9%)이 확인되었다. 페이지 확인 1,595건의 등급 1·2·3은 911·568·116건(57.1·35.6·7.3%)이며 페이지 미확인은 70건이다.",
        713: "웨이퍼, 포토, 식각, 증착 등 공정교육에는 화학물질·가스·고온·장비 위험이 포함되지만, 구체적 예방대책인 등급 3은 네 분야 중 비중이 가장 낮았다.",
        714: "제조 분야는 등급 1과 2가 92.7%를 차지한다. 공정 원리의 설명을 위험성평가, 안전한 작업절차, 차단·격리와 비상대응으로 연결해야 한다.",
        715: "제조 분야는 기본 안전요소를 실천 중심 교육으로 전환하는 것이 핵심 과제다.",
        717: "반도체 장비 분야 19개 분석문서에서는 총 3,699건(28.7%)이 확인되었다. 페이지 확인 3,698건의 등급 1·2·3은 1,164·1,503·1,031건(31.5·40.6·27.9%)이며 페이지 미확인은 1건이다.",
        718: "장비 분야는 기계·전기·압력·진공·고온과 유지보수 위험이 중심이며, 등급 3 비중이 네 분야 중 가장 높아 보호구·안전장치·작업절차가 비교적 구체적으로 제시되었다.",
        719: "그럼에도 등급 1·2가 72.1%이고 급성사고 예방에 치우쳐 있어 화학물질 노출, 직업병과 장기 건강영향을 함께 보완해야 한다.",
        720: "장비 분야는 구체적 교육의 강점을 유지하면서 보이지 않는 건강위험까지 범위를 넓혀야 한다.",
        722: "반도체 재료 분야 24개 분석문서에서는 총 6,264건(48.7%)으로 전체의 절반 가까이가 확인되었다. 페이지 확인 5,595건의 등급 1·2·3은 2,215·2,293·1,087건(39.6·41.0·19.4%)이며 페이지 미확인은 669건이다.",
        723: "화학물질, 특수가스, 용매, 식각액, 세정액 관련 위험이 집중되어 화학물질·MSDS·누출·폭발·인화 키워드가 많이 나타났다.",
        724: "보호구, 취급방법, 저장·관리 등 구체적 내용도 확인되었지만 등급 1·2가 80.6%여서 노출경로, 건강영향과 직업병 예방으로 확장할 필요가 있다.",
        725: "재료 분야는 출현건수와 등급 3 건수가 가장 많지만 페이지 미확인도 669건으로 많으므로, 위치정보를 보완해 등급 판정의 완결성을 높여야 한다.",
        726: "재료 분야는 안전보건 내용의 양적 중심이면서도 건강영향 중심 교육과 원문 위치 보완이 함께 필요한 분야다.",
        728: "표 11. NCS 반도체 교과서 분야별 안전보건 키워드 출현건수와 등급 분포",
        730: "분석 문서 수",
        731: "출현 건수",
        732: "등급 1·2·3(건)",
        733: "페이지 미확인(건)",
        734: "출현 비율(%)",
        736: "32",
        737: "1,247",
        738: "579·349·246",
        739: "73",
        740: "9.7",
        742: "14",
        743: "1,665",
        744: "911·568·116",
        745: "70",
        746: "12.9",
        748: "19",
        749: "3,699",
        750: "1,164·1,503·1,031",
        751: "1",
        752: "28.7",
        754: "24",
        755: "6,264",
        756: "2,215·2,293·1,087",
        757: "669",
        758: "48.7",
        760: "89",
        761: "12,875",
        762: "4,869·4,713·2,480",
        763: "813",
        764: "100.0",
        765: "그림 3. NCS 분야별 안전보건 등급 1~3 출현건수 분포(등급 판정 12,062건; 페이지 미확인 813건 제외)",
        766: "3) 안전보건 등급별 키워드 분석",
        767: "등급 분류와 구성비는 페이지 수가 아니라 원문 위치와 문맥을 확인한 개별 키워드 출현건수를 기준으로 한다.",
        768: "NCS도 교과서와 같은 기준으로 등급 1(미흡·없음), 등급 2(형식적 언급), 등급 3(구체적 대책)의 3단계로 분석하였다. 이 기준은 단어의 존재보다 실제 예방행동으로 연결되는 내용 수준을 평가한다.",
        769: "등급 1은 키워드가 나타나지만 작업자 안전보건과 직접 연결되지 않거나 기술·품질 설명에 머물러 교육내용으로 미흡한 경우이다.",
        770: "‘안전’ 4,259건 중 페이지 확인이 가능한 출현은 3,932건이며, 그중 등급 1이 1,781건으로 가장 많았다. 자주 등장하는 단어라도 구체적 대책을 담았는지는 별도로 평가해야 한다.",
        771: "등급 2는 위험이나 주의 필요성을 알리지만 위험요인·예방절차·대응방법을 구체적으로 제시하지 않은 형식적 언급이다. 전체 등급 판정이 가능한 12,062건 가운데 등급 2는 4,713건(39.1%)이었다.",
        772: "위험·누출·폭발·화재 등의 출현도 등급 2가 많은 편이어서 사고 메커니즘, 점검방법과 비상 시 행동요령을 구체적으로 연결할 필요가 있다.",
        773: "등급 3은 위험요인, 건강영향, 보호조치, 작업절차, 응급조치 또는 비상대응이 구체적으로 제시된 수준이다. 전체 등급 판정 건수 중 등급 3은 2,480건(20.6%)으로, 교과서의 9.3%보다는 높지만 등급 1·2보다 적었다.",
        774: "보호구는 등급 3이 437건으로 비교적 많고, 방사선·화재·누출에서도 구체적 대책이 확인되었다. 반면 직업병·질병·유해인자 등 만성 건강위험 관련 출현은 절대량이 적었다.",
        775: "공정안전관리는 7건 중 등급 3이 5건, PSM은 8건 중 등급 3이 4건이어서 등장할 때는 구체적이지만, 빈도 자체가 너무 적어 체계적인 공정안전교육으로 보기 어렵다.",
        776: "종합하면 등급 판정이 가능한 12,062건에서 등급 1은 4,869건(40.4%), 등급 2는 4,713건(39.1%), 등급 3은 2,480건(20.6%)이었다. 미흡하거나 형식적인 등급 1·2가 79.4%를 차지했다.",
        777: "전체 12,875건 중 원문 페이지가 확인되지 않은 813건(6.3%)은 등급을 임의로 부여하지 않고 미분류로 분리했다. 이 건들은 분야별 합계에는 포함하되 등급 구성비의 분모 12,062건에서는 제외했다.",
        778: "페이지 정보는 원문 위치를 확인하기 위한 보조자료로만 사용하고, 등급 분포와 분야 비율은 출현건수로 계산하였다.",
        779: "따라서 한 페이지에 여러 키워드가 반복되어도 각 출현 문맥의 등급을 개별 반영하며, 페이지 수와 출현건수의 비율을 혼용하지 않는다.",
        780: "NCS 자료는 안전 관련 용어를 상당량 포함하지만 구체적 예방대책은 5건 중 약 1건이다. 특히 직업병, 질병, 유해인자와 장기 노출 교육을 강화해야 한다.",
        782: "표 12. NCS 반도체 교과서 안전보건 등급별 출현건수 분석 결과(등급 판정 12,062건)",
        784: "출현 건수",
        785: "등급 판정 12,062건 대비 비율",
        787: "4,869건",
        788: "40.4%",
        790: "4,713건",
        791: "39.1%",
        793: "2,480건",
        794: "20.6%",
        795: "그림 4. NCS 안전보건 등급별 출현건수 분포(등급 판정 12,062건; 페이지 미확인 813건 제외)",
        797: "NCS 반도체 학습모듈에서 총 12,875건을 확인했으며, 페이지 미확인 813건을 제외한 12,062건의 등급 분포는 등급 1 4,869건(40.4%), 등급 2 4,713건(39.1%), 등급 3 2,480건(20.6%)이었다.",
        798: "등급 1·2가 79.4%를 차지해 안전보건 내용이 양적으로 늘었어도 질적 수준과 구조적 균형에는 한계가 있었다. 분야별로는 재료 48.7%, 장비 28.7%, 제조 12.9%, 개발 9.7%로 편차가 컸다.",
        799: "장비 분야는 등급 3 비중이 상대적으로 높았지만, 재료 분야는 출현량과 함께 페이지 미확인 건수도 많았다. 개발·제조 분야의 안전보건 출현은 적고, 직업병·질병·유해인자·장기 노출 같은 건강위험 교육도 부족했다.",
        800: "따라서 향후 교과서는 사고뿐 아니라 직업병, 작업환경, 화학물질 건강영향, 법·제도와 공정안전관리를 포함하고, ‘위험요인–예방조치–비상대응’을 실제 직무와 사례에 연결하는 실천 중심 교육으로 구성할 필요가 있다.",
        861: "표 13은 연구진이 원문을 읽어 정리한 수기 사례표로, 키워드 검출 행의 자동 판정과 기준이 다르다. 자동 판정의 워크북 라벨과 수기 표의 실제 쪽 차이는 기존 페이지 마커의 묶음 및 정렬 오차에서 비롯되며, 두 자료는 대체로 같은 대목을 가리킨다.",
        862: "앞 절의 키워드 등급 비율은 출현건수 기준으로 계산하였다.",
        863: "페이지 수는 사고사례의 원문 위치를 확인하는 정보로만 제시하였다.",
    }
    expected = {431: "본 연구에서는", 433: "키워드 분석 결과", 540: "본 연구에서는", 554: "표 8.", 598: "표 9.", 633: "NCS 기반", 647: "제목 빼고", 728: "표 11.", 782: "표 12."}
    for index, value in replacements.items():
        editor.set(index, value, expected.get(index))

    textbook_order = [
        "안전", "보호구", "위험", "화학물질", "진동", "보건", "누출", "방사선",
        "먼지", "안전보건", "부상", "중독", "작업환경", "소음", "유해인자", "인화",
        "PSM", "화재", "폭발", "질병", "분진", "감전",
    ]
    for row, name in enumerate(textbook_order):
        base = 443 + row * 4
        editor.set(base, name)
        editor.set(base + 1, f"{tk[name]['total']:,}")
        editor.set(base + 2, grade_feature(tk[name]))
        editor.set(base + 3, TEXTBOOK_INTERPRETATION[name])
    editor.set(531, "사망·끼임·산업안전보건법·MSDS / 추락·공정안전관리·직업병·물질안전보건자료")
    editor.set(532, "4·3·3·2건 / 각 0건")
    editor.set(533, "하위 8개 키워드(4개는 미검출)")
    editor.set(534, "사고결과·기계재해·법제도·화학물질 정보전달과 미검출 영역의 보완 필요")

    ncs_order = ["안전", "화학물질", "위험", "보호구", "누출", "인화", "MSDS", "폭발", "진동", "화재", "방사선", "보건", "작업환경"]
    for row, name in enumerate(ncs_order):
        base = 653 + row * 4
        editor.set(base, name)
        editor.set(base + 1, f"{nk[name]['total']:,}")
        editor.set(base + 2, grade_feature(nk[name]))
        editor.set(base + 3, NCS_INTERPRETATION[name])


def svg_to_bmp(svg: str) -> bytes:
    command = shutil.which("magick") or shutil.which("convert")
    if not command:
        raise RuntimeError("ImageMagick is required to regenerate the embedded report charts")
    font = "/System/Library/Fonts/Supplemental/AppleGothic.ttf"
    args = [command, "-font", font, "svg:-", "BMP3:-"]
    result = subprocess.run(args, input=svg.encode("utf-8"), capture_output=True)
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", errors="replace"))
    return result.stdout


def stacked_svg(title: str, categories: list[str], series: list[tuple[str, str, list[int]]], note: str) -> str:
    width, height = 1100, 680
    left, right, top, bottom = 150, 60, 110, 150
    chart_w, chart_h = width - left - right, height - top - bottom
    totals = [sum(values[i] for _, _, values in series) for i in range(len(categories))]
    maximum = max(totals) * 1.12
    bar_w = min(130, chart_w / (len(categories) * 1.8))
    gap = chart_w / len(categories)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">', '<rect width="100%" height="100%" fill="white"/>', f'<text x="{width/2}" y="48" text-anchor="middle" font-family="AppleGothic" font-size="28" font-weight="700">{html.escape(title)}</text>']
    for step in range(6):
        value = maximum * step / 5
        y = top + chart_h - chart_h * step / 5
        parts.append(f'<line x1="{left}" y1="{y:.1f}" x2="{left+chart_w}" y2="{y:.1f}" stroke="#d8dee8"/>')
        parts.append(f'<text x="{left-12}" y="{y+6:.1f}" text-anchor="end" font-family="Arial,sans-serif" font-size="16" fill="#475569">{value:,.0f}</text>')
    for i, category in enumerate(categories):
        x = left + gap * (i + 0.5) - bar_w / 2
        y_cursor = top + chart_h
        for label, color, values in series:
            value = values[i]
            segment = chart_h * value / maximum
            y_cursor -= segment
            parts.append(f'<rect x="{x:.1f}" y="{y_cursor:.1f}" width="{bar_w:.1f}" height="{segment:.1f}" fill="{color}"/>')
            if segment > 35:
                parts.append(f'<text x="{x+bar_w/2:.1f}" y="{y_cursor+segment/2+6:.1f}" text-anchor="middle" font-family="Arial,sans-serif" font-size="17" font-weight="700" fill="white">{value:,}</text>')
        parts.append(f'<text x="{x+bar_w/2:.1f}" y="{top+chart_h+32}" text-anchor="middle" font-family="AppleGothic" font-size="19">{html.escape(category)}</text>')
    legend_x = left
    legend_y = height - 72
    for label, color, _ in series:
        parts.append(f'<rect x="{legend_x}" y="{legend_y-16}" width="22" height="22" fill="{color}"/>')
        parts.append(f'<text x="{legend_x+30}" y="{legend_y+2}" font-family="AppleGothic" font-size="18">{html.escape(label)}</text>')
        legend_x += 200
    parts.append(f'<text x="{width/2}" y="{height-24}" text-anchor="middle" font-family="AppleGothic" font-size="16" fill="#475569">{html.escape(note)}</text>')
    parts.append('</svg>')
    return "".join(parts)


def chart_images(data: dict) -> dict[str, bytes]:
    textbook = data["corpora"]["교과서"]
    ncs = data["corpora"]["NCS"]
    colors = [("등급 1 미흡·없음", "#64748b"), ("등급 2 형식적 언급", "#f59e0b"), ("등급 3 구체적 대책", "#0f766e")]
    textbook_svg = stacked_svg(
        "반도체 교과서 안전보건 등급별 출현건수",
        ["전체"],
        [(label, color, [textbook["grades"][str(i)]]) for i, (label, color) in enumerate(colors, 1)],
        "총 1,293건 · 출현건수 기준",
    )
    group_names = ["개발", "제조", "장비", "재료"]
    lookup = {group["name"].replace("반도체", ""): group for group in ncs["groups"]}
    ncs_groups = [lookup[name] for name in group_names]
    fields_svg = stacked_svg(
        "NCS 분야별 안전보건 등급 출현건수",
        group_names,
        [(label, color, [group["grades"][str(i)] for group in ncs_groups]) for i, (label, color) in enumerate(colors, 1)],
        "등급 판정 12,062건 · 페이지 미확인 813건 제외",
    )
    ncs_svg = stacked_svg(
        "NCS 안전보건 등급별 출현건수",
        ["전체"],
        [(label, color, [ncs["grades"][str(i)]]) for i, (label, color) in enumerate(colors, 1)],
        "등급 판정 12,062건 · 페이지 미확인 813건 제외",
    )
    return {
        "BinData/image1.BMP": svg_to_bmp(textbook_svg),
        "BinData/image2.BMP": svg_to_bmp(fields_svg),
        "BinData/image3.BMP": svg_to_bmp(ncs_svg),
    }


def write_package(source: Path, output: Path, section: bytes, images: dict[str, bytes]) -> None:
    # 원본은 백업이 없다 — 같은 파일(심볼릭 링크·하드 링크 포함)에는 쓰지 않는다.
    if output.exists() and output.samefile(source):
        raise ValueError(f"출력 경로가 원본 파일과 같습니다: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=output.parent, suffix=".hwpx", delete=False) as temporary:
        temporary_path = Path(temporary.name)
    try:
        with zipfile.ZipFile(source) as source_zip, zipfile.ZipFile(temporary_path, "w") as output_zip:
            # HWPX requires the mimetype entry to be the first ZIP entry and
            # stored without compression. Some readers reject otherwise valid
            # XML packages as damaged documents.
            output_zip.writestr("mimetype", source_zip.read("mimetype"), compress_type=zipfile.ZIP_STORED)
            for item in source_zip.infolist():
                if item.filename == "mimetype":
                    continue
                payload = source_zip.read(item.filename)
                if item.filename == "Contents/section0.xml":
                    payload = section
                elif item.filename in images:
                    payload = images[item.filename]
                if item.filename == "Contents/content.hpf" and "BinData/image7.BMP" in images:
                    marker = b"</opf:manifest>"
                    extra = b'<opf:item id="image7" href="BinData/image7.BMP" media-type="image/BMP" isEmbeded="1"/>'
                    if extra not in payload:
                        payload = payload.replace(marker, extra + marker)
                output_zip.writestr(item, payload)
            for name, payload in images.items():
                if name not in source_zip.namelist():
                    output_zip.writestr(name, payload, compress_type=zipfile.ZIP_STORED)
        temporary_path.replace(output)
    finally:
        temporary_path.unlink(missing_ok=True)


def write_markdown(path: Path, data: dict) -> None:
    textbook = data["corpora"]["교과서"]
    ncs = data["corpora"]["NCS"]
    lines = [
        "# 제3장 1~3절 분석데이터 수정 검토본 (2026-09-09)",
        "",
        "> 분류 기준은 페이지가 아니라 개별 키워드 출현건수이며, 등급 1~3 정의를 교과서와 NCS에 동일하게 적용했다.",
        "",
        "## 핵심 합계",
        "",
        "교과서 1,293건, NCS 12,875건을 출현건수 기준으로 집계했다.",
        "",
        "| 영역 | 전체 출현 | 등급 판정 | 등급 1 | 등급 2 | 등급 3 | 페이지 미확인 |",
        "|---|---:|---:|---:|---:|---:|---:|",
        f"| 교과서 | {textbook['total']:,}건 | {textbook['graded']:,}건 | {textbook['grades']['1']:,}건 (54.5%) | {textbook['grades']['2']:,}건 (36.2%) | {textbook['grades']['3']:,}건 (9.3%) | 0건 |",
        f"| NCS | {ncs['total']:,}건 | {ncs['graded']:,}건 | {ncs['grades']['1']:,}건 (40.4%) | {ncs['grades']['2']:,}건 (39.1%) | {ncs['grades']['3']:,}건 (20.6%) | {ncs['grades']['unpaged']:,}건 |",
        "",
        "## 교과서 분야별",
        "",
        "| 분야 | 출현건수 | 등급 1·2·3 |",
        "|---|---:|---:|",
        "| 개발 | 142 | 120·22·0 |",
        "| 제조 | 345 | 287·54·4 |",
        "| 장비 | 291 | 134·126·31 |",
        "| 재료·인프라 | 515 | 164·266·85 |",
        "",
        "## NCS 분야별",
        "",
        "| 분야 | 분석문서 | 출현건수 | 등급 1·2·3 | 페이지 미확인 |",
        "|---|---:|---:|---:|---:|",
        "| 개발 | 32 | 1,247 | 579·349·246 | 73 |",
        "| 제조 | 14 | 1,665 | 911·568·116 | 70 |",
        "| 장비 | 19 | 3,699 | 1,164·1,503·1,031 | 1 |",
        "| 재료 | 24 | 6,264 | 2,215·2,293·1,087 | 669 |",
        "",
        "## 해석 기준",
        "",
        "- 등급 1: 안전보건과 직접 연결되지 않거나 기술·품질 설명에 머문 미흡한 언급",
        "- 등급 2: 위험·주의 필요성은 있지만 구체적 예방절차가 없는 형식적 언급",
        "- 등급 3: 위험요인, 보호조치, 작업절차, 응급조치·비상대응을 구체적으로 제시한 내용",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_changes(path: Path, source: Path, output: Path) -> None:
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    text = f"""# 분석데이터 수정 목록 (2026-09-09)

- 원본 보존: `{source.name}` (SHA-256 `{digest}`)
- 수정본: `{output.name}`
- 데이터 원천: `semantic_keyword_recount_20260909.xlsx`에서 생성한 `docs/semantic_recount_data.js`
- 수정 범위: 제3장 교과서·NCS 키워드 빈도, 분야별 분포, 등급별 분포, 표 7~12, 그림 2~4, 소결
- 집계 기준: 페이지 → 키워드 출현건수
- 등급 기준: 등급 1 미흡·없음 / 등급 2 형식적 언급 / 등급 3 구체적 대책
- 유지 범위: 제3장 3절 사고사례 원자료와 제4장 이후 본문
"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--markdown", type=Path)
    parser.add_argument("--changes", type=Path)
    args = parser.parse_args()

    default_source = None
    if args.source is None or args.output is None:
        default_source = normalized_glob(ROOT / "data", FEEDBACK_SOURCE_PATTERN)
    source = args.source or default_source
    output = args.output or feedback_variant(default_source, "분석데이터수정_20260909")
    markdown = args.markdown or (ROOT / "data" / "교정-반도체 교재_제3장_1-3절_분석데이터수정_20260909.md")
    changes = args.changes or (ROOT / "data" / "교정-반도체 교재_분석데이터수정_20260909_수정목록.md")
    data = load_recount()
    with zipfile.ZipFile(source) as archive:
        editor = ReportEditor(archive.read("Contents/section0.xml"))
    refresh_text(editor, data)
    write_package(source, output, editor.serialize(), chart_images(data))
    write_markdown(markdown, data)
    write_changes(changes, source, output)
    print(output)


if __name__ == "__main__":
    main()

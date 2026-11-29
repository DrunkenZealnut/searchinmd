# Gap Analysis: hwpx-report-data-refresh

> Date: 2026-09-09 | Design: `docs/02-design/features/hwpx-report-data-refresh.design.md`

## Match Rate: 100%

## Summary

설계한 6개 항목을 모두 구현했다. HWPX의 본문·표 셀·내장 그림을 출현건수 기준으로 갱신했고, 원본 보존·재현 스크립트·검토용 문서·수정목록을 함께 생성했다.

## Implemented Items

- [x] `Contents/section0.xml` 문단과 표 7~12의 셀을 서식 구조를 유지해 교체
- [x] 교과서 1,293건과 등급 705/468/120 반영
- [x] NCS 12,875건, 판정 12,062건, 등급 4,869/4,713/2,480, 미확인 813건 반영
- [x] 그림 2~4를 출현건수 차트로 재생성해 기존 BinData 연결에 삽입
- [x] 수정 HWPX, 검토용 Markdown, 수정목록 생성
- [x] ZIP CRC, XML 파싱, 핵심 합계, 구 수치 제거, 원본 SHA-256 보존 검증

## Missing Items

- 없음

## Verification Evidence

- `python3 -m unittest -v test_update_hwpx_report.py`: 1/1 PASS
- `node outputs/test-dashboard-data.js`: 18/18 PASS
- `unzip -t ..._분석데이터수정_20260909.hwpx`: 오류 없음
- 독립 합계 검사: 교과서 키워드 합 1,293, NCS 키워드 합 12,875, 등급 합 및 원본 해시 PASS
- 그림 2~4 BMP를 PNG로 변환해 제목·범례·수치를 육안 확인

## Recommendations

1. 한컴오피스에서 최종 페이지 나눔과 표 셀 높이만 출판 전 확인한다.
2. 재집계 파일이 바뀌면 `python3 update_hwpx_report.py`로 같은 산출물을 다시 생성한다.


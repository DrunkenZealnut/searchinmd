// Offline QR encoding/decoding using macOS frameworks; no network services.
import Foundation
import CoreImage
import AppKit
import Vision

let mode = CommandLine.arguments[1]
let input = FileHandle.standardInput.readDataToEndOfFile()
let jobs = try JSONSerialization.jsonObject(with: input) as! [[String:String]]
var results = [[String:Any]]()
for job in jobs {
    let path = job["path"]!
    if mode == "generate" {
        let filter = CIFilter(name: "CIQRCodeGenerator")!
        filter.setValue(job["url"]!.data(using: .utf8)!, forKey: "inputMessage")
        filter.setValue("M", forKey: "inputCorrectionLevel")
        let ci = filter.outputImage!
        let cg = CIContext().createCGImage(ci, from: ci.extent)!
        let png = NSBitmapImageRep(cgImage: cg).representation(using: .png, properties: [:])!
        try png.write(to: URL(fileURLWithPath:path), options: .withoutOverwriting)
    } else {
        let request = VNDetectBarcodesRequest()
        request.symbologies = [.qr]
        try VNImageRequestHandler(url: URL(fileURLWithPath:path)).perform([request])
        results.append(["path":path,"payloads":(request.results ?? []).compactMap{$0.payloadStringValue}])
    }
}
let data = try JSONSerialization.data(withJSONObject:results,options:[.sortedKeys])
print(String(data:data,encoding:.utf8)!)

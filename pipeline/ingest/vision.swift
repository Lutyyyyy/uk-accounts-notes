// Apple Vision as a second OCR. Usage: vision IMAGE...  One line per word: image index, confidence 0-1, x, y, w, h (0-1, origin top left), text.
import Foundation
import ImageIO
import Vision

for (index, path) in CommandLine.arguments.dropFirst().enumerated() {
    guard let source = CGImageSourceCreateWithURL(URL(fileURLWithPath: path) as CFURL, nil),
          let image = CGImageSourceCreateImageAtIndex(source, 0, nil) else {
        FileHandle.standardError.write("cannot read image \(index)\n".data(using: .utf8)!); exit(2)
    }
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = false   // it would "correct" what is printed
    request.recognitionLanguages = ["en-GB"]
    request.minimumTextHeight = 0.004
    do { try VNImageRequestHandler(cgImage: image, options: [:]).perform([request]) } catch {
        FileHandle.standardError.write("page \(index): \(error)\n".data(using: .utf8)!); exit(3)
    }
    for observation in request.results ?? [] {
        guard let candidate = observation.topCandidates(1).first else { continue }
        let text = candidate.string
        for word in text.split(whereSeparator: { $0.isWhitespace }) {
            let box = (try? candidate.boundingBox(for: word.startIndex..<word.endIndex))??.boundingBox ?? observation.boundingBox
            print("\(index)\t\(candidate.confidence)\t\(box.minX)\t\(1 - box.maxY)\t\(box.width)\t\(box.height)\t\(word)")
        }
    }
}

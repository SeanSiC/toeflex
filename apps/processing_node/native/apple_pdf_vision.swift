import AppKit
import Darwin
import Foundation
import PDFKit
import Vision

private let adapterVersion = "1.0.0"
private let renderScale = 2.0
private let embeddedTextMinimum = 200

struct Observation: Codable {
    let page: Int
    let text: String
    let confidence: Float
    let x: Double
    let y: Double
    let width: Double
    let height: Double
    let pageWidth: Double
    let pageHeight: Double
}

struct PageResult: Codable {
    let page: Int
    let width: Double
    let height: Double
    let embeddedTextCharacters: Int
    let strategy: String
    let renderedImage: String
    let observations: [Observation]
}

struct AdapterReport: Codable {
    let schemaVersion: String
    let adapter: String
    let adapterVersion: String
    let sourceFormat: String
    let pageCount: Int
    let processedPageCount: Int
    let latencyMilliseconds: Int
    let peakResidentBytes: UInt64
    let runtimeVersions: [String: String]
    let pages: [PageResult]
}

enum AdapterFailure: Error {
    case invalidArguments
    case unreadableDocument
    case renderFailed(Int)
    case encodingFailed
}

func render(_ page: PDFPage, width: Int, height: Int) throws -> CGImage {
    let image = page.thumbnail(of: NSSize(width: width, height: height), for: .mediaBox)
    var proposed = CGRect(origin: .zero, size: image.size)
    guard let rendered = image.cgImage(forProposedRect: &proposed, context: nil, hints: nil) else {
        throw AdapterFailure.renderFailed(0)
    }
    return rendered
}

func writePNG(_ image: CGImage, to path: URL) throws {
    let representation = NSBitmapImageRep(cgImage: image)
    guard let data = representation.representation(using: .png, properties: [:]) else {
        throw AdapterFailure.encodingFailed
    }
    try data.write(to: path, options: .atomic)
}

func nativeObservations(page: PDFPage, pageNumber: Int, bounds: CGRect) -> [Observation] {
    let selections = page.selection(for: bounds)?.selectionsByLine() ?? []
    return selections.compactMap { selection in
        let text = (selection.string ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        if text.isEmpty { return nil }
        let region = selection.bounds(for: page)
        return Observation(
            page: pageNumber,
            text: text,
            confidence: 1.0,
            x: region.minX,
            y: bounds.height - region.maxY,
            width: region.width,
            height: region.height,
            pageWidth: bounds.width,
            pageHeight: bounds.height
        )
    }
}

func visionObservations(
    image: CGImage,
    pageNumber: Int,
    pageWidth: Double,
    pageHeight: Double
) throws -> [Observation] {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = true
    request.recognitionLanguages = ["en-US"]
    request.minimumTextHeight = 0.008
    let handler = VNImageRequestHandler(cgImage: image, options: [:])
    try handler.perform([request])
    let observations = request.results ?? []
    return observations.compactMap { observation in
        guard let candidate = observation.topCandidates(1).first else { return nil }
        let box = observation.boundingBox
        return Observation(
            page: pageNumber,
            text: candidate.string,
            confidence: candidate.confidence,
            x: box.minX * pageWidth,
            y: (1.0 - box.maxY) * pageHeight,
            width: box.width * pageWidth,
            height: box.height * pageHeight,
            pageWidth: pageWidth,
            pageHeight: pageHeight
        )
    }.sorted {
        if abs($0.y - $1.y) > 2.0 { return $0.y < $1.y }
        return $0.x < $1.x
    }
}

func peakResidentBytes() -> UInt64 {
    var usage = rusage()
    guard getrusage(RUSAGE_SELF, &usage) == 0 else { return 0 }
    return UInt64(max(0, usage.ru_maxrss))
}

func main() throws {
    guard CommandLine.arguments.count >= 3 else { throw AdapterFailure.invalidArguments }
    let input = URL(fileURLWithPath: CommandLine.arguments[1])
    let output = URL(fileURLWithPath: CommandLine.arguments[2], isDirectory: true)
    let maxPages = CommandLine.arguments.count >= 4 ? Int(CommandLine.arguments[3]) : nil
    try FileManager.default.createDirectory(
        at: output,
        withIntermediateDirectories: true
    )
    guard let document = PDFDocument(url: input) else {
        throw AdapterFailure.unreadableDocument
    }
    let started = ProcessInfo.processInfo.systemUptime
    let pageLimit = min(document.pageCount, maxPages ?? document.pageCount)
    var pages: [PageResult] = []
    for index in 0..<pageLimit {
        guard let page = document.page(at: index) else { continue }
        let pageNumber = index + 1
        let bounds = page.bounds(for: .mediaBox)
        let pixelWidth = max(1, Int((bounds.width * renderScale).rounded()))
        let pixelHeight = max(1, Int((bounds.height * renderScale).rounded()))
        let image = try render(page, width: pixelWidth, height: pixelHeight)
        let filename = String(format: "page-%04d.png", pageNumber)
        try writePNG(image, to: output.appendingPathComponent(filename))
        let embedded = page.string ?? ""
        let embeddedCharacters = embedded.filter { !$0.isWhitespace }.count
        let strategy: String
        let observations: [Observation]
        if embeddedCharacters >= embeddedTextMinimum {
            strategy = "pdfkit-text"
            observations = nativeObservations(
                page: page,
                pageNumber: pageNumber,
                bounds: bounds
            )
        } else {
            strategy = "vision-ocr"
            observations = try visionObservations(
                image: image,
                pageNumber: pageNumber,
                pageWidth: bounds.width,
                pageHeight: bounds.height
            )
        }
        pages.append(
            PageResult(
                page: pageNumber,
                width: bounds.width,
                height: bounds.height,
                embeddedTextCharacters: embeddedCharacters,
                strategy: strategy,
                renderedImage: filename,
                observations: observations
            )
        )
    }
    let elapsed = Int(
        ((ProcessInfo.processInfo.systemUptime - started) * 1000.0).rounded()
    )
    let pdfKitVersion = Bundle(for: PDFDocument.self)
        .object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "system"
    let report = AdapterReport(
        schemaVersion: "1.0.0",
        adapter: "apple-pdfkit-vision",
        adapterVersion: adapterVersion,
        sourceFormat: "pdf",
        pageCount: document.pageCount,
        processedPageCount: pages.count,
        latencyMilliseconds: elapsed,
        peakResidentBytes: peakResidentBytes(),
        runtimeVersions: [
            "macos": ProcessInfo.processInfo.operatingSystemVersionString,
            "pdfkit": pdfKitVersion,
            "vision-request-revision": String(VNRecognizeTextRequest().revision),
        ],
        pages: pages
    )
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys]
    FileHandle.standardOutput.write(try encoder.encode(report))
}

do {
    try main()
} catch {
    FileHandle.standardError.write(
        Data("apple-pdfkit-vision failed: \(String(describing: error))\n".utf8)
    )
    exit(1)
}

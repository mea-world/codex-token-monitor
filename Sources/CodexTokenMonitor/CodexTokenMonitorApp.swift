import AppKit
import CSQLite
import Foundation
import SwiftUI

@main
struct CodexTokenMonitorApp: App {
    @StateObject private var store = UsageStore()

    var body: some Scene {
        MenuBarExtra("AI Token Meter", systemImage: "gauge.with.dots.needle.bottom.50percent") {
            MonitorRootView(store: store)
                .frame(width: 640, height: 720)
                .environment(\.dynamicTypeSize, .xLarge)
        }
        .menuBarExtraStyle(.window)
    }
}

struct ChatUsage: Identifiable, Hashable {
    let id: String
    let provider: String
    let title: String
    let updatedAt: Date
    let tokens: Int64
    let inputTokens: Int64
    let cachedInputTokens: Int64
    let outputTokens: Int64
    let reasoningTokens: Int64
    let model: String
    let cwd: String
    let promptCount: Int
    let pricedPromptCount: Int
    let tokenCostPicoUSD: Int64
    let tokensAvailable: Bool
}

struct PromptUsage: Identifiable, Hashable {
    let id: String
    let provider: String
    let preview: String
    let submittedAt: Date
    let timestampSource: String
    let tokensAvailable: Bool
    let totalTokens: Int64
    let inputTokens: Int64
    let cachedInputTokens: Int64
    let outputTokens: Int64
    let reasoningTokens: Int64
    let model: String
    let reasoningEffort: String
    let serviceTier: String
    let costStatus: String
    let costStatusDetail: String
    let tokenCostPicoUSD: Int64?
}

@MainActor
final class UsageStore: ObservableObject {
    @Published private(set) var chats: [ChatUsage] = []
    @Published private(set) var prompts: [PromptUsage] = []
    @Published private(set) var lastRefresh: Date?
    @Published private(set) var errorMessage: String?
    @Published private(set) var isRefreshing = false
    @Published var selectedChat: ChatUsage?

    private var timer: Timer?

    init() {
        refresh()
        timer = Timer.scheduledTimer(withTimeInterval: 12, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.refresh() }
        }
    }

    func refresh() {
        guard !isRefreshing else { return }
        isRefreshing = true
        Task {
            let collection = await Task.detached(priority: .utility) {
                CollectorRunner.run()
            }.value
            defer { isRefreshing = false }
            do {
                chats = try UsageDatabase.loadChats(limit: 5)
                if let selectedChat {
                    prompts = try UsageDatabase.loadPrompts(threadID: selectedChat.id, limit: 20)
                    self.selectedChat = chats.first(where: { $0.id == selectedChat.id }) ?? selectedChat
                }
                lastRefresh = Date()
                errorMessage = collection.warning
            } catch {
                errorMessage = error.localizedDescription
            }
        }
    }

    func select(_ chat: ChatUsage) {
        selectedChat = chat
        do {
            prompts = try UsageDatabase.loadPrompts(threadID: chat.id, limit: 20)
            errorMessage = nil
        } catch {
            prompts = []
            errorMessage = error.localizedDescription
        }
    }

    func showOverview() {
        selectedChat = nil
        prompts = []
    }
}

enum MonitorPaths {
    static var applicationSupport: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/Codex Token Monitor", isDirectory: true)
    }

    static var database: URL {
        applicationSupport.appendingPathComponent("usage.sqlite3")
    }
}

enum CollectorRunner {
    struct Result: Sendable {
        let warning: String?
    }

    static func run() -> Result {
        guard let script = Bundle.module.url(forResource: "collector", withExtension: "py") else {
            return Result(warning: "Collector incorporato non trovato.")
        }
        let process = Process()
        let output = Pipe()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        process.arguments = [script.path, "--json"]
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        do {
            try process.run()
            process.waitUntilExit()
        } catch {
            return Result(warning: "Impossibile avviare il collector locale.")
        }
        guard process.terminationStatus == 0 else {
            return Result(warning: "Il collector non ha completato l'aggiornamento.")
        }
        let data = output.fileHandleForReading.readDataToEndOfFile()
        guard
            let payload = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
        else {
            return Result(warning: "Risposta non valida dal collector locale.")
        }
        let sourceErrors = (payload["source_errors"] as? NSNumber)?.intValue ?? 0
        return Result(
            warning: sourceErrors > 0
                ? "Aggiornamento parziale: \(sourceErrors) sorgenti locali non sono state lette."
                : nil
        )
    }
}

enum UsageDatabase {
    static func loadChats(limit: Int) throws -> [ChatUsage] {
        guard FileManager.default.fileExists(atPath: MonitorPaths.database.path) else {
            return []
        }
        return try withDatabase { database in
            let sql = """
                SELECT
                    thread_id, provider, title, updated_at_ms, tokens_used,
                    input_tokens, cached_input_tokens, output_tokens,
                    reasoning_output_tokens, model, cwd, usage_available,
                    (SELECT COUNT(*) FROM prompts p WHERE p.thread_id = chats.thread_id) AS prompt_count,
                    (
                        SELECT COUNT(*)
                        FROM prompts p
                        JOIN prompt_costs pc ON pc.turn_id = p.turn_id
                        WHERE p.thread_id = chats.thread_id
                          AND pc.pricing_version = COALESCE(
                              (SELECT value FROM metadata WHERE key = 'pricing_version'), ''
                          )
                          AND pc.status = 'priced'
                    ) AS priced_prompt_count,
                    COALESCE((
                        SELECT SUM(pc.total_cost_picusd)
                        FROM prompts p
                        JOIN prompt_costs pc ON pc.turn_id = p.turn_id
                        WHERE p.thread_id = chats.thread_id
                          AND pc.pricing_version = COALESCE(
                              (SELECT value FROM metadata WHERE key = 'pricing_version'), ''
                          )
                          AND pc.status = 'priced'
                    ), 0) AS token_cost_picusd
                FROM chats
                WHERE archived = 0 AND source_kind = 'user'
                ORDER BY updated_at_ms DESC
                LIMIT ?
            """
            var statement: OpaquePointer?
            guard sqlite3_prepare_v2(database, sql, -1, &statement, nil) == SQLITE_OK else {
                throw databaseError(database)
            }
            defer { sqlite3_finalize(statement) }
            sqlite3_bind_int(statement, 1, Int32(limit))
            var result: [ChatUsage] = []
            while sqlite3_step(statement) == SQLITE_ROW {
                result.append(
                    ChatUsage(
                        id: text(statement, 0),
                        provider: text(statement, 1),
                        title: text(statement, 2),
                        updatedAt: Date(timeIntervalSince1970: Double(sqlite3_column_int64(statement, 3)) / 1000),
                        tokens: sqlite3_column_int64(statement, 4),
                        inputTokens: sqlite3_column_int64(statement, 5),
                        cachedInputTokens: sqlite3_column_int64(statement, 6),
                        outputTokens: sqlite3_column_int64(statement, 7),
                        reasoningTokens: sqlite3_column_int64(statement, 8),
                        model: text(statement, 9),
                        cwd: text(statement, 10),
                        promptCount: Int(sqlite3_column_int(statement, 12)),
                        pricedPromptCount: Int(sqlite3_column_int(statement, 13)),
                        tokenCostPicoUSD: sqlite3_column_int64(statement, 14),
                        tokensAvailable: sqlite3_column_int(statement, 11) != 0
                    )
                )
            }
            return result
        }
    }

    static func loadPrompts(threadID: String, limit: Int) throws -> [PromptUsage] {
        guard FileManager.default.fileExists(atPath: MonitorPaths.database.path) else {
            return []
        }
        return try withDatabase { database in
            let sql = """
                SELECT p.turn_id, c.provider, p.prompt_preview, p.submitted_at_ms,
                       p.timestamp_source, p.usage_available, p.total_tokens,
                       p.input_tokens, p.cached_input_tokens, p.output_tokens,
                       p.reasoning_output_tokens,
                       COALESCE(NULLIF(p.model, ''), c.model) AS model,
                       COALESCE(
                           NULLIF(p.reasoning_effort, ''),
                           json_extract(p.turn_context_json, '$.effort'),
                           json_extract(p.turn_context_json, '$.reasoning_effort'),
                           ''
                       ) AS reasoning_effort,
                       p.service_tier,
                       COALESCE(pc.status, 'not_calculated') AS cost_status,
                       COALESCE(pc.status_detail, 'Costo non ancora calcolato.') AS cost_status_detail,
                       pc.total_cost_picusd
                FROM prompts p
                JOIN chats c ON c.thread_id = p.thread_id
                LEFT JOIN prompt_costs pc
                  ON pc.turn_id = p.turn_id
                 AND pc.pricing_version = COALESCE(
                     (SELECT value FROM metadata WHERE key = 'pricing_version'), ''
                 )
                WHERE p.thread_id = ?
                ORDER BY p.submitted_at_ms DESC
                LIMIT ?
            """
            var statement: OpaquePointer?
            guard sqlite3_prepare_v2(database, sql, -1, &statement, nil) == SQLITE_OK else {
                throw databaseError(database)
            }
            defer { sqlite3_finalize(statement) }
            sqlite3_bind_text(statement, 1, threadID, -1, SQLITE_TRANSIENT)
            sqlite3_bind_int(statement, 2, Int32(limit))
            var result: [PromptUsage] = []
            while sqlite3_step(statement) == SQLITE_ROW {
                result.append(
                    PromptUsage(
                        id: text(statement, 0),
                        provider: text(statement, 1),
                        preview: text(statement, 2),
                        submittedAt: Date(timeIntervalSince1970: Double(sqlite3_column_int64(statement, 3)) / 1000),
                        timestampSource: text(statement, 4),
                        tokensAvailable: sqlite3_column_int(statement, 5) != 0,
                        totalTokens: sqlite3_column_int64(statement, 6),
                        inputTokens: sqlite3_column_int64(statement, 7),
                        cachedInputTokens: sqlite3_column_int64(statement, 8),
                        outputTokens: sqlite3_column_int64(statement, 9),
                        reasoningTokens: sqlite3_column_int64(statement, 10),
                        model: text(statement, 11),
                        reasoningEffort: text(statement, 12),
                        serviceTier: text(statement, 13),
                        costStatus: text(statement, 14),
                        costStatusDetail: text(statement, 15),
                        tokenCostPicoUSD: optionalInt64(statement, 16)
                    )
                )
            }
            return result
        }
    }

    private static func withDatabase<T>(_ body: (OpaquePointer) throws -> T) throws -> T {
        var database: OpaquePointer?
        let flags = SQLITE_OPEN_READONLY | SQLITE_OPEN_FULLMUTEX
        guard sqlite3_open_v2(MonitorPaths.database.path, &database, flags, nil) == SQLITE_OK,
              let database else {
            defer { if database != nil { sqlite3_close(database) } }
            throw NSError(domain: "CodexTokenMonitor", code: 1, userInfo: [
                NSLocalizedDescriptionKey: "Impossibile aprire il database locale."
            ])
        }
        defer { sqlite3_close(database) }
        sqlite3_busy_timeout(database, 2_000)
        return try body(database)
    }

    private static func text(_ statement: OpaquePointer?, _ index: Int32) -> String {
        guard let pointer = sqlite3_column_text(statement, index) else { return "" }
        return String(cString: pointer)
    }

    private static func optionalInt64(_ statement: OpaquePointer?, _ index: Int32) -> Int64? {
        guard sqlite3_column_type(statement, index) != SQLITE_NULL else { return nil }
        return sqlite3_column_int64(statement, index)
    }

    private static func databaseError(_ database: OpaquePointer?) -> NSError {
        let message = database.flatMap(sqlite3_errmsg).map(String.init(cString:)) ?? "Errore SQLite"
        return NSError(domain: "CodexTokenMonitor", code: 2, userInfo: [
            NSLocalizedDescriptionKey: message
        ])
    }
}

private let SQLITE_TRANSIENT = unsafeBitCast(-1, to: sqlite3_destructor_type.self)

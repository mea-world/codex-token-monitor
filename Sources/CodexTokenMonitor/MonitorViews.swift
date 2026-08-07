import AppKit
import SwiftUI

struct MonitorRootView: View {
    @ObservedObject var store: UsageStore

    var body: some View {
        Group {
            if let selected = store.selectedChat {
                ChatDetailView(store: store, chat: selected)
            } else {
                OverviewView(store: store)
            }
        }
        .background(Color(nsColor: .windowBackgroundColor))
    }
}

struct OverviewView: View {
    @ObservedObject var store: UsageStore

    private var visibleTotal: Int64 {
        store.chats.reduce(0) { total, chat in
            total + (chat.tokensAvailable ? chat.tokens : 0)
        }
    }

    private var visibleTokensAvailable: Bool {
        store.chats.contains { $0.tokensAvailable }
    }

    private var visibleCostPicoUSD: Int64 {
        store.chats.reduce(0) { $0 + $1.tokenCostPicoUSD }
    }

    private var visiblePromptCount: Int {
        store.chats.reduce(0) { $0 + $1.promptCount }
    }

    private var visiblePricedPromptCount: Int {
        store.chats.reduce(0) { $0 + $1.pricedPromptCount }
    }

    var body: some View {
        VStack(spacing: 0) {
            HeaderView(
                title: "AI Token Meter",
                subtitle: "Codex, Claude Code e Cursor · ultime 5 chat"
            ) {
                VStack(alignment: .trailing, spacing: 8) {
                    TokenBadge(
                        value: visibleTotal,
                        tint: .accentColor,
                        available: visibleTokensAvailable,
                        partial: visibleTokensAvailable && store.chats.contains { !$0.tokensAvailable }
                    )
                    CostBadge(
                        picoUSD: visibleCostPicoUSD,
                        pricedCount: visiblePricedPromptCount,
                        totalCount: visiblePromptCount
                    )
                }
            }

            Divider()

            if store.chats.isEmpty {
                ContentUnavailableView(
                    "Nessun dato disponibile",
                    systemImage: "gauge.with.dots.needle.0percent",
                    description: Text("Il collector cercherà le chat locali di Codex, Claude Code e Cursor al prossimo aggiornamento.")
                )
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ScrollView {
                    LazyVStack(spacing: 10) {
                        ForEach(store.chats) { chat in
                            Button {
                                store.select(chat)
                            } label: {
                                ChatRow(chat: chat)
                            }
                            .buttonStyle(.plain)
                        }
                    }
                    .padding(18)
                }
            }

            FooterView(store: store)
        }
    }
}

struct ChatDetailView: View {
    @ObservedObject var store: UsageStore
    let chat: ChatUsage

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 14) {
                Button {
                    store.showOverview()
                } label: {
                    Image(systemName: "chevron.left")
                        .font(.title3.bold())
                        .frame(width: 34, height: 34)
                }
                .buttonStyle(.borderless)

                VStack(alignment: .leading, spacing: 2) {
                    Text(chat.title)
                        .font(.title3.bold())
                        .lineLimit(2)
                    HStack(spacing: 8) {
                        ProviderBadge(provider: chat.provider)
                        Text("\(chat.promptCount) prompt")
                            .font(.body)
                            .foregroundStyle(.secondary)
                    }
                }

                Spacer()
                VStack(alignment: .trailing, spacing: 8) {
                    TokenBadge(
                        value: chat.tokens,
                        tint: .orange,
                        available: chat.tokensAvailable,
                        partial: false
                    )
                    CostBadge(
                        picoUSD: chat.tokenCostPicoUSD,
                        pricedCount: chat.pricedPromptCount,
                        totalCount: chat.promptCount
                    )
                    ModelBadge(model: chat.model)
                }
            }
            .padding(18)

            HStack(spacing: 12) {
                MetricCard(label: "Input", value: chat.inputTokens, color: .blue, available: chat.tokensAvailable)
                MetricCard(label: "In cache", value: chat.cachedInputTokens, color: .green, available: chat.tokensAvailable)
                MetricCard(label: "Output", value: chat.outputTokens, color: .purple, available: chat.tokensAvailable)
                MetricCard(
                    label: "Ragionamento",
                    value: chat.reasoningTokens,
                    color: .orange,
                    available: chat.tokensAvailable && chat.provider.lowercased() == "codex"
                )
            }
            .padding(.horizontal, 18)

            Label(
                "I costi appaiono solo con token, modello e tariffa riconciliabili; non equivalgono ai crediti degli abbonamenti e non includono i tool.",
                systemImage: "info.circle.fill"
            )
            .font(.callout.weight(.medium))
            .foregroundStyle(.secondary)
            .padding(.horizontal, 18)
            .padding(.vertical, 14)

            Divider()

            if store.prompts.isEmpty {
                ContentUnavailableView(
                    "Nessun prompt indicizzato",
                    systemImage: "text.bubble",
                    description: Text("La chat è conteggiata; i dettagli appariranno dopo la prossima scansione del transcript.")
                )
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ScrollView {
                    LazyVStack(spacing: 10) {
                        ForEach(store.prompts) { prompt in
                            PromptRow(prompt: prompt)
                        }
                    }
                    .padding(18)
                }
            }

            FooterView(store: store)
        }
    }
}

struct HeaderView<Trailing: View>: View {
    let title: String
    let subtitle: String
    @ViewBuilder let trailing: Trailing

    var body: some View {
        HStack {
            VStack(alignment: .leading, spacing: 3) {
                Text(title).font(.title2.bold())
                Text(subtitle).font(.body).foregroundStyle(.secondary)
            }
            Spacer()
            trailing
        }
        .padding(18)
    }
}

struct ChatRow: View {
    let chat: ChatUsage

    var body: some View {
        HStack(spacing: 12) {
            ZStack {
                RoundedRectangle(cornerRadius: 12)
                    .fill(Color.accentColor.opacity(0.16))
                Image(systemName: providerIcon)
                    .font(.title3)
                    .foregroundStyle(Color.accentColor)
            }
            .frame(width: 50, height: 50)

            VStack(alignment: .leading, spacing: 7) {
                Text(chat.title)
                    .font(.headline)
                    .foregroundStyle(.primary)
                    .lineLimit(2)
                HStack(spacing: 9) {
                    Label {
                        Text(chat.updatedAt, style: .relative)
                    } icon: {
                        Image(systemName: "clock")
                    }
                    Text("\(chat.promptCount) prompt")
                    ProviderBadge(provider: chat.provider)
                    ModelBadge(model: chat.model)
                }
                .font(.callout)
                .foregroundStyle(.secondary)
                .lineLimit(1)
            }

            Spacer(minLength: 8)
            VStack(alignment: .trailing, spacing: 7) {
                TokenBadge(
                    value: chat.tokens,
                    tint: .orange,
                    available: chat.tokensAvailable,
                    partial: false
                )
                CostBadge(
                    picoUSD: chat.tokenCostPicoUSD,
                    pricedCount: chat.pricedPromptCount,
                    totalCount: chat.promptCount
                )
            }
            Image(systemName: "chevron.right")
                .font(.body.bold())
                .foregroundStyle(.secondary)
        }
        .padding(15)
        .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 14))
        .overlay {
            RoundedRectangle(cornerRadius: 14)
                .stroke(Color.primary.opacity(0.14), lineWidth: 1)
        }
        .contentShape(Rectangle())
    }

    private var providerIcon: String {
        switch chat.provider.lowercased() {
        case "claude": return "sparkles"
        case "cursor": return "cursorarrow.rays"
        default: return "bubble.left.and.bubble.right.fill"
        }
    }
}

struct PromptRow: View {
    let prompt: PromptUsage

    var body: some View {
        VStack(alignment: .leading, spacing: 13) {
            HStack(alignment: .center, spacing: 12) {
                Text("PROMPT")
                    .font(.caption.bold())
                    .foregroundStyle(.secondary)
                if prompt.timestampSource == "provider" {
                    Text(prompt.submittedAt, style: .time)
                        .font(.callout.monospacedDigit())
                        .foregroundStyle(.secondary)
                } else {
                    Text("Ora N/D")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                        .help("Il transcript locale di Cursor conserva l'ordine, ma non l'ora dei singoli messaggi.")
                }
                Spacer()
            }

            PromptConfigurationBadges(prompt: prompt)

            Text(prompt.preview.isEmpty ? "Prompt senza anteprima" : prompt.preview)
                .font(.body.weight(.semibold))
                .foregroundStyle(.primary)
                .lineSpacing(4)
                .lineLimit(5)

            HStack(spacing: 12) {
                MetricCard(label: "Input", value: prompt.inputTokens, color: .blue, available: prompt.tokensAvailable)
                MetricCard(label: "In cache", value: prompt.cachedInputTokens, color: .green, available: prompt.tokensAvailable)
                MetricCard(label: "Output", value: prompt.outputTokens, color: .purple, available: prompt.tokensAvailable)
                MetricCard(
                    label: "Ragionamento",
                    value: prompt.reasoningTokens,
                    color: .orange,
                    available: prompt.tokensAvailable && prompt.provider.lowercased() == "codex"
                )
            }

            HStack {
                Text("Totale consumato")
                    .font(.callout.weight(.semibold))
                    .foregroundStyle(.secondary)
                Spacer()
                Text(prompt.tokensAvailable ? "\(TokenFormat.full(prompt.totalTokens)) token" : "N/D")
                    .font(.headline.monospacedDigit())
                    .foregroundStyle(.orange)
            }

            Divider()

            HStack {
                VStack(alignment: .leading, spacing: 3) {
                    Text("Costo token API")
                        .font(.callout.weight(.semibold))
                    Text(prompt.tokenCostPicoUSD == nil ? prompt.costStatusDetail : "USD · listino versionato")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .lineLimit(2)
                }
                Spacer()
                if let cost = prompt.tokenCostPicoUSD {
                    Text(CostFormat.usd(picoUSD: cost))
                        .font(.title3.monospacedDigit().bold())
                        .foregroundStyle(.green)
                        .accessibilityLabel("Costo token API \(CostFormat.usd(picoUSD: cost))")
                } else {
                    Text("N/D")
                        .font(.headline.bold())
                        .foregroundStyle(.secondary)
                        .help(prompt.costStatusDetail)
                }
            }
        }
        .padding(16)
        .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 14))
        .overlay {
            RoundedRectangle(cornerRadius: 14)
                .stroke(Color.primary.opacity(0.14), lineWidth: 1)
        }
    }
}

struct TokenBadge: View {
    let value: Int64
    let tint: Color
    let available: Bool
    let partial: Bool

    var body: some View {
        Text(label)
            .font(.headline.monospacedDigit().bold())
            .foregroundStyle(tint)
            .padding(.horizontal, 11)
            .padding(.vertical, 7)
            .background(tint.opacity(0.12), in: Capsule())
            .accessibilityLabel(available ? "\(TokenFormat.full(value)) token" : "Token non disponibili")
    }

    private var label: String {
        guard available else { return "Token N/D" }
        let amount = "\(TokenFormat.compact(value)) tok"
        return partial ? "Parziale \(amount)" : amount
    }
}

struct CostBadge: View {
    let picoUSD: Int64
    let pricedCount: Int
    let totalCount: Int

    private var isComplete: Bool {
        totalCount > 0 && pricedCount == totalCount
    }

    private var label: String {
        guard pricedCount > 0 else { return "Costo N/D" }
        let amount = CostFormat.usd(picoUSD: picoUSD)
        return isComplete ? "\(amount) API" : "Parziale \(amount)"
    }

    var body: some View {
        Label(label, systemImage: "dollarsign.circle.fill")
            .font(.callout.monospacedDigit().bold())
            .foregroundStyle(pricedCount > 0 ? Color.green : Color.secondary)
            .padding(.horizontal, 10)
            .padding(.vertical, 6)
            .background(Color.green.opacity(pricedCount > 0 ? 0.12 : 0.06), in: Capsule())
            .fixedSize(horizontal: true, vertical: false)
            .help(
                isComplete
                    ? "Costo token API completo per \(pricedCount) prompt."
                    : "Costo disponibile per \(pricedCount) prompt su \(totalCount); il totale chat non viene stimato."
            )
    }
}

struct ModelBadge: View {
    let model: String

    var body: some View {
        Label(model.isEmpty ? "Modello non rilevato" : model, systemImage: "cpu")
            .font(.callout.weight(.semibold))
            .foregroundStyle(.blue)
            .padding(.horizontal, 9)
            .padding(.vertical, 5)
            .background(Color.blue.opacity(0.12), in: Capsule())
            .fixedSize(horizontal: true, vertical: false)
    }
}

struct ProviderBadge: View {
    let provider: String

    private var presentation: (label: String, icon: String, color: Color) {
        switch provider.lowercased() {
        case "claude":
            return ("Claude Code", "sparkles", .orange)
        case "cursor":
            return ("Cursor", "cursorarrow.rays", .purple)
        default:
            return ("Codex", "terminal.fill", .green)
        }
    }

    var body: some View {
        Label(presentation.label, systemImage: presentation.icon)
            .font(.caption.weight(.semibold))
            .foregroundStyle(presentation.color)
            .padding(.horizontal, 8)
            .padding(.vertical, 4)
            .background(presentation.color.opacity(0.12), in: Capsule())
            .fixedSize(horizontal: true, vertical: false)
    }
}

struct PromptConfigurationBadges: View {
    let prompt: PromptUsage

    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 8) {
                badges
            }

            VStack(alignment: .leading, spacing: 8) {
                ProviderBadge(provider: prompt.provider)
                ModelBadge(model: prompt.model)
                HStack(spacing: 8) {
                    EffortBadge(effort: prompt.reasoningEffort)
                    SpeedBadge(serviceTier: prompt.serviceTier)
                }
            }
        }
    }

    @ViewBuilder
    private var badges: some View {
        ProviderBadge(provider: prompt.provider)
        ModelBadge(model: prompt.model)
        EffortBadge(effort: prompt.reasoningEffort)
        SpeedBadge(serviceTier: prompt.serviceTier)
    }
}

struct EffortBadge: View {
    let effort: String

    private var label: String {
        let value = effort.trimmingCharacters(in: .whitespacesAndNewlines)
        return value.isEmpty ? "Effort · N/D" : "Effort · \(value.uppercased())"
    }

    var body: some View {
        SettingBadge(label: label, systemImage: "brain.head.profile", color: .purple)
    }
}

struct SpeedBadge: View {
    let serviceTier: String

    private var presentation: (label: String, color: Color) {
        switch serviceTier.lowercased() {
        case "priority", "fast":
            return ("Velocità · FAST", .orange)
        case "default", "standard":
            return ("Velocità · STANDARD", .green)
        case "":
            return ("Velocità · N/D", .gray)
        default:
            return ("Velocità · \(serviceTier.uppercased())", .blue)
        }
    }

    var body: some View {
        SettingBadge(label: presentation.label, systemImage: "bolt.fill", color: presentation.color)
    }
}

struct SettingBadge: View {
    let label: String
    let systemImage: String
    let color: Color

    var body: some View {
        Label(label, systemImage: systemImage)
            .font(.callout.weight(.semibold))
            .foregroundStyle(color)
            .padding(.horizontal, 9)
            .padding(.vertical, 5)
            .background(color.opacity(0.12), in: Capsule())
            .fixedSize(horizontal: true, vertical: false)
    }
}

struct MetricCard: View {
    let label: String
    let value: Int64
    let color: Color
    let available: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(label)
                .font(.caption.weight(.semibold))
                .foregroundStyle(.secondary)
            Text(available ? TokenFormat.full(value) : "N/D")
                .font(.callout.monospacedDigit().bold())
                .foregroundStyle(color)
                .lineLimit(1)
                .minimumScaleFactor(0.75)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 10)
        .padding(.vertical, 9)
        .background(color.opacity(0.10), in: RoundedRectangle(cornerRadius: 10))
        .overlay {
            RoundedRectangle(cornerRadius: 10)
                .stroke(color.opacity(0.24), lineWidth: 1)
        }
    }
}

struct FooterView: View {
    @ObservedObject var store: UsageStore

    var body: some View {
        VStack(spacing: 0) {
            Divider()
            HStack {
                if store.isRefreshing {
                    ProgressView()
                        .controlSize(.small)
                    Text("Aggiornamento…")
                        .foregroundStyle(.secondary)
                } else if let error = store.errorMessage {
                    Label(error, systemImage: "exclamationmark.triangle.fill")
                        .foregroundStyle(.orange)
                        .lineLimit(2)
                } else if let refresh = store.lastRefresh {
                    Label("Aggiornato \(refresh.formatted(date: .omitted, time: .standard))", systemImage: "checkmark.circle.fill")
                        .foregroundStyle(.secondary)
                }
                Spacer()
                Button {
                    store.refresh()
                } label: {
                    Image(systemName: "arrow.clockwise")
                }
                .buttonStyle(.borderless)
                .controlSize(.large)
                .help("Aggiorna")
                .disabled(store.isRefreshing)
                Button("Esci") {
                    NSApplication.shared.terminate(nil)
                }
                .buttonStyle(.borderless)
                .controlSize(.large)
            }
            .font(.callout)
            .padding(.horizontal, 18)
            .padding(.vertical, 12)
        }
    }
}

enum TokenFormat {
    static func compact(_ value: Int64) -> String {
        let number = Double(value)
        if value >= 1_000_000_000 {
            return String(format: "%.2fB", number / 1_000_000_000)
        }
        if value >= 1_000_000 {
            return String(format: "%.2fM", number / 1_000_000)
        }
        if value >= 1_000 {
            return String(format: "%.1fK", number / 1_000)
        }
        return String(value)
    }

    static func full(_ value: Int64) -> String {
        value.formatted(.number.grouping(.automatic))
    }
}

enum CostFormat {
    static func usd(picoUSD: Int64) -> String {
        let amount = NSDecimalNumber(value: picoUSD).dividing(
            by: NSDecimalNumber(value: 1_000_000_000_000 as Int64)
        )
        let formatter = NumberFormatter()
        formatter.numberStyle = .currency
        formatter.currencyCode = "USD"
        formatter.currencySymbol = "$"
        formatter.locale = Locale(identifier: "it_IT")
        formatter.minimumFractionDigits = 2
        formatter.maximumFractionDigits = 12
        return formatter.string(from: amount) ?? "$0,00"
    }
}

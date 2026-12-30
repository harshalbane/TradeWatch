using System.Runtime.CompilerServices;
using Microsoft.Extensions.AI;
using Microsoft.Extensions.Logging.Abstractions;

namespace TradeWatch.Service.Tests;

internal static class Fakes
{
    public static TickerBriefing Briefing() => new(new FakeData(), new FakeQuotes(), NullLogger<TickerBriefing>.Instance);
    public static AgentModel Model(IChatClient? client) => new(NullLogger<AgentModel>.Instance, client);
}

internal sealed class FakeProgress<TRun> : IRunProgress<TRun>
{
    public List<TRun> Steps { get; } = [];
    public System.Collections.Concurrent.ConcurrentQueue<(string? Agent, string Kind, string Text)> Log { get; } = new();

    public Task ReportAsync(TRun run)
    {
        Steps.Add(run);
        return Task.CompletedTask;
    }

    public Task LogAsync(string? agent, string kind, string text)
    {
        Log.Enqueue((agent, kind, text));
        return Task.CompletedTask;
    }
}

internal sealed class FakeQuotes : ILiveQuotes
{
    public QuoteResponse GetLatest(QuoteInstrument instrument) => new("ABC", "XNYS", "Example", "NYSE", "USD", 12.34m,
        12m, 0.34m, 2.83m, new(2026, 12, 24, 18, 0, 0, TimeSpan.Zero), false, DateTimeOffset.UtcNow);

    public IntradaySession? Intraday { get; init; }
    public IntradaySession? GetIntraday(QuoteInstrument instrument) => Intraday;

    public Research GetResearch(QuoteInstrument instrument) => new(
        new(null, null, null, null, null, null, null, null, null, null, 12.5, 10, null, null, null, null),
        [new("Example wins contract", "", "Wire", "https://example.com", new(2026, 12, 23, 9, 0, 0, TimeSpan.Zero), "")],
        null, DateTimeOffset.UtcNow, null);
}

internal sealed class FakeData : IMarketData
{
    public ValueTask<Bar[]> GetBarsAsync(string ticker, string mic, string period, CancellationToken cancellationToken) =>
        new([new Bar(new(2026, 12, 24), 10, 13, 9, 12, 100)]);

    public ValueTask<SignalsResponse> GetSignalsAsync(string ticker, string mic, string period, CancellationToken cancellationToken) =>
        new(new SignalsResponse([new("MACD Bullish Cross", "", true, "MACD 1 > 0", "", "", "")], 12));
}

internal sealed class FakeCrowd(CrowdPost[]? posts) : ICrowdSource
{
    public Task<IReadOnlyList<CrowdPost>> GetPostsAsync(string ticker, CancellationToken cancellationToken) =>
        posts is null ? throw new HttpRequestException("blocked") : Task.FromResult<IReadOnlyList<CrowdPost>>(posts);
}

internal sealed class FakeModel(Func<IList<ChatMessage>, ChatResponseUpdate[]> reply, Exception? failure = null) : IChatClient
{
    public List<IList<ChatMessage>> Requests { get; } = [];

    public async IAsyncEnumerable<ChatResponseUpdate> GetStreamingResponseAsync(IEnumerable<ChatMessage> messages,
        ChatOptions? options = null, [EnumeratorCancellation] CancellationToken cancellationToken = default)
    {
        var request = messages.ToList();
        Requests.Add(request);
        await Task.Yield();
        foreach (var update in reply(request)) yield return update;
        if (failure is not null) throw failure;
    }

    public async Task<ChatResponse> GetResponseAsync(IEnumerable<ChatMessage> messages, ChatOptions? options = null,
        CancellationToken cancellationToken = default)
    {
        var request = messages.ToList();
        lock (Requests) Requests.Add(request);
        await Task.Yield();
        var response = reply(request).ToChatResponse();
        response.ModelId = "fake-model";
        return response;
    }
    public object? GetService(Type serviceType, object? serviceKey = null) => null;
    public void Dispose() { }
}

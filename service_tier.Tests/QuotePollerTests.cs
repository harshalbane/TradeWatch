using System.Net;
using System.Net.Http.Json;
using System.Threading.Channels;
using Microsoft.AspNetCore.SignalR;
using Microsoft.Extensions.Caching.Hybrid;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Logging.Abstractions;

namespace TradeWatch.Service.Tests;

public class QuotePollerTests
{
    [Fact]
    public async Task SendsEachTabOnlyItsOwnTickerAndForgetsClosedTabs()
    {
        using var host = new Harness();
        host.Poller.Watch("tab-a", new("AAA", null));
        host.Poller.Watch("tab-b", new("BBB", null));
        await host.Poller.StartAsync(default);

        var latest = new Dictionary<string, MarketSnapshot>();
        while (latest.Count < 2 || latest.Values.Any(snapshot => !snapshot.History.Checked))
        {
            var (connections, snapshot) = await host.NextUpdate();
            latest[Assert.Single(connections)] = snapshot;
        }

        Assert.Equal(("AAA", "XNYS", 11m), Key(latest["tab-a"]));
        Assert.Equal(("BBB", "XNYS", 11m), Key(latest["tab-b"]));
        Assert.Equal(10m, latest["tab-a"].Quote!.ChangePct);

        host.Poller.Unwatch("tab-a");
        Assert.Null(host.Poller.GetLatest(new("AAA", null)));
        Assert.NotNull(host.Poller.GetLatest(new("BBB", null)));
        await host.Poller.StopAsync(default);
    }

    [Fact]
    public async Task SecondTabGetsTheExistingPriceWithoutAnotherRequest()
    {
        using var host = new Harness();
        var instrument = new QuoteInstrument("AAA", null);
        host.Poller.Watch("tab-a", instrument);
        await host.Poller.StartAsync(default);
        while (!(await host.NextUpdate()).Snapshot.History.Checked) { }

        var second = host.Poller.Watch("tab-b", instrument);

        Assert.Equal(11m, second.Quote?.Price);
        Assert.Equal(1, host.Requests.Count(path => path.Contains("intraday")));
        await host.Poller.StopAsync(default);
    }

    [Fact]
    public async Task PassesOnTheReasonATickerFailed()
    {
        using var host = new Harness(HttpStatusCode.NotFound);
        host.Poller.Watch("tab-a", new("NOPE", null));
        await host.Poller.StartAsync(default);

        var (_, snapshot) = await host.NextUpdate();

        Assert.Null(snapshot.Quote);
        Assert.Equal("Yahoo has no data.", snapshot.Error);
        await host.Poller.StopAsync(default);
    }

    [Fact]
    public async Task OneFailedSourceDoesNotHideTheRestOfTheResearch()
    {
        using var host = new Harness { NewsDown = true };
        host.Poller.Watch("tab-a", new("AAA", null));
        await host.Poller.StartAsync(default);

        Research? research;
        while ((research = (await host.NextUpdate()).Snapshot.Research) is null) { }

        Assert.Equal((5e9, "bullish"), (research.Stats?.MarketCap, research.Agents?.Consensus));
        Assert.Null(research.News);
        Assert.Equal("News is down.", research.Error);
        await host.Poller.StopAsync(default);
    }

    private static (string, string?, decimal?) Key(MarketSnapshot snapshot) => (snapshot.Ticker, snapshot.Mic, snapshot.Quote?.Price);

    private sealed class Harness : HttpMessageHandler, IHttpClientFactory, IHubContext<QuoteHub, IQuoteUpdates>, IHubClients<IQuoteUpdates>
    {
        private readonly Channel<(IReadOnlyList<string>, MarketSnapshot)> updates =
            Channel.CreateUnbounded<(IReadOnlyList<string>, MarketSnapshot)>();
        private readonly ServiceProvider services;
        private readonly HttpStatusCode status;

        public Harness(HttpStatusCode status = HttpStatusCode.OK)
        {
            this.status = status;
            var collection = new ServiceCollection();
            collection.AddHybridCache();
            services = collection.BuildServiceProvider();
            Poller = new(this, services.GetRequiredService<HybridCache>(),
                new(this, new LocalAgents(this), NullLogger<TickerResearch>.Instance), this, NullLogger<QuotePoller>.Instance);
        }

        public QuotePoller Poller { get; }
        public bool NewsDown { get; init; }
        public System.Collections.Concurrent.ConcurrentQueue<string> Requests { get; } = new();

        public async Task<(IReadOnlyList<string> Connections, MarketSnapshot Snapshot)> NextUpdate() =>
            await updates.Reader.ReadAsync().AsTask().WaitAsync(TimeSpan.FromSeconds(10));

        public HttpClient CreateClient(string name) => new(this, disposeHandler: false) { BaseAddress = new("http://data/") };

        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
        {
            var path = request.RequestUri!.AbsolutePath;
            Requests.Enqueue(path);
            object body = path switch
            {
                "/internal/us-market-session" => new { sessionDate = "2026-12-24", completedSession = "2026-12-24", isMarketOpen = false, isSettled = true, closesAt = "2026-12-24T18:00:00Z" },
                _ when status != HttpStatusCode.OK => new { detail = "Yahoo has no data." },
                _ when path.Contains("news") && NewsDown => new { detail = "News is down." },
                _ when path.Contains("news") => new[] { new { title = "Story", summary = "", source = "Wire", url = "https://example.com", publishedAt = (string?)null, sentiment = "" } },
                _ when path.Contains("stats") => new CompanyStats("Tech", null, 5e9, null, null, null, null, null, null, null, 10, null, null, null, null, null),
                _ when path.Contains("agents") => new AgentBoard("local", "bullish", 1, 0, 0, "", [new("Trend", "", "", "bullish", "", "")]),
                _ when path.Contains("history") => new { mic = "XNYS", through = "2026-12-24" },
                _ => new
                {
                    mic = "XNYS", name = "Example", exchange = "NYSE", sessionDate = "2026-12-24", currency = "USD", prevClose = 10,
                    candles = new[] { new { time = 1798135140, open = 10, high = 12, low = 9, close = 11, volume = 100 } },
                },
            };
            var code = path.EndsWith("us-market-session") ? HttpStatusCode.OK
                : NewsDown && path.Contains("news") ? HttpStatusCode.BadGateway : status;
            return Task.FromResult(new HttpResponseMessage(code)
            {
                Content = JsonContent.Create(body),
            });
        }

        public IHubClients<IQuoteUpdates> Clients => this;
        IQuoteUpdates IHubClients<IQuoteUpdates>.Clients(IReadOnlyList<string> connectionIds) => new Recorder(connectionIds, updates.Writer);
        public IGroupManager Groups => throw new NotSupportedException();
        public IQuoteUpdates All => throw new NotSupportedException();
        public IQuoteUpdates AllExcept(IReadOnlyList<string> excludedConnectionIds) => throw new NotSupportedException();
        public IQuoteUpdates Client(string connectionId) => throw new NotSupportedException();
        public IQuoteUpdates Group(string groupName) => throw new NotSupportedException();
        public IQuoteUpdates GroupExcept(string groupName, IReadOnlyList<string> excludedConnectionIds) => throw new NotSupportedException();
        IQuoteUpdates IHubClients<IQuoteUpdates>.Groups(IReadOnlyList<string> groupNames) => throw new NotSupportedException();
        public IQuoteUpdates User(string userId) => throw new NotSupportedException();
        public IQuoteUpdates Users(IReadOnlyList<string> userIds) => throw new NotSupportedException();

        protected override void Dispose(bool disposing)
        {
            if (disposing) services.Dispose();
            base.Dispose(disposing);
        }

        private sealed class Recorder(IReadOnlyList<string> connections, ChannelWriter<(IReadOnlyList<string>, MarketSnapshot)> writer) : IQuoteUpdates
        {
            public Task AgentRunUpdated(AgentRun run) => Task.CompletedTask;
            public Task DayTraderUpdated(DayTraderRun run) => Task.CompletedTask;
            public Task SwarmUpdated(SwarmRun run) => Task.CompletedTask;
            public Task AgentLogAdded(AgentLogEntry entry) => Task.CompletedTask;
            public Task SnapshotUpdated(MarketSnapshot snapshot)
            {
                writer.TryWrite((connections, snapshot));
                return Task.CompletedTask;
            }
        }
    }
}

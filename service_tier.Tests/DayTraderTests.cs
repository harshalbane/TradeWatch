using System.Net;
using System.Text;
using Microsoft.Extensions.AI;
using Microsoft.Extensions.Logging.Abstractions;

namespace TradeWatch.Service.Tests;

public class DayTraderTests
{
    private static readonly DateTimeOffset Now = new(2026, 12, 28, 19, 0, 0, TimeSpan.Zero);

    [Fact]
    public void CrowdCountsPeopleNotPostsAndDropsNoise()
    {
        CrowdPost[] posts =
        [
            Post(1, 1, "$ABC breaking down below support", "Bearish"),
            Post(1, 5, "$ABC loading up here, looks great", "Bullish"),
            Post(1, 6, "$ABC still holding my shares tight", "Bullish"),
            Post(1, 7, "$ABC fourth post from the same person", "Bullish"),
            Post(2, 8, "$ABC volume picking up on this move", "Bullish"),
            Post(3, 9, "$ABC VOLUME picking up on this move!!", "Bullish"),
            Post(4, 10, "$ABC 🚀🚀🚀 https://spam.example/abc", "Bullish"),
            Post(5, 11, "Join my room for alerts on all of these", "Bullish", tickers: 8),
            Post(6, 60 * 25, "$ABC yesterday's news is not useful", "Bullish"),
        ];

        var (mood, kept) = Crowd.Filter(posts, Now);

        Assert.Equal((9, 4, 2), (mood.Read, mood.Kept, mood.People));
        Assert.Equal((1, 1), (mood.Bullish, mood.Bearish));
        Assert.DoesNotContain(kept, post => post.Text.Contains("spam"));
    }

    [Fact]
    public async Task ReadsStockTwitsPagesAndDecodesText()
    {
        var requests = new List<string>();
        var http = new HttpClient(new StubHandler(request =>
        {
            requests.Add(request.RequestUri!.PathAndQuery);
            var more = requests.Count == 1 ? "true" : "false";
            return """{"cursor":{"more":MORE,"max":50},"messages":[{"body":"$ABC don&#39;t miss","created_at":"2026-12-28T18:00:00Z","user":{"id":7},"symbols":[{}],"entities":{"sentiment":{"basic":"Bullish"}}},{"body":"x","created_at":"2026-12-28T18:00:00Z","user":{"id":8},"entities":{"sentiment":null}}]}""".Replace("MORE", more);
        })) { BaseAddress = new("https://api.example/2/") };

        var posts = await new StockTwits(http).GetPostsAsync("ABC", default);

        Assert.Equal(["/2/streams/symbol/ABC.json", "/2/streams/symbol/ABC.json?max=50"], requests);
        Assert.Equal(4, posts.Count);
        Assert.Equal((7, "$ABC don't miss", "Bullish", 1), (posts[0].Author, posts[0].Text, posts[0].Tag, posts[0].TickerCount));
    }

    [Fact]
    public void DayChartCalculatesVwapAndOpeningRange()
    {
        var chart = Chart();

        Assert.Equal((100, 101, 99), (chart.Open, chart.High, chart.Low));
        Assert.Equal((101, 99), (chart.OpeningHigh, chart.OpeningLow));
        Assert.Equal(100, chart.Vwap!.Value, 3);
        Assert.Equal(2, chart.TypicalRange, 3);
        Assert.Equal(1, chart.RecentVolumeRatio!.Value, 3);
    }

    [Theory]
    [InlineData("long", 100, 98, 104, null)]
    [InlineData("short", 100, 102, 96, null)]
    [InlineData("long", 100, 102, 104, "stop < entry < target")]
    [InlineData("short", 100, 98, 104, "target < entry < stop")]
    [InlineData("long", 103, 100, 110, "more than 2%")]
    [InlineData("long", 100, 99, 104, "typical five-minute candle is 2.00")]
    [InlineData("long", 100, 98, 102, "only 1.00 times")]
    public void RejectsPlansThatBreakTheRules(string decision, double entry, double stop, double target, string? problem)
    {
        var (plan, found) = DayTrader.Check(Answer(decision, entry, stop, target), Chart());

        if (problem is null) Assert.Equal(2, plan!.RewardToRisk);
        else Assert.Contains(problem, found);
        Assert.Equal(problem is null, plan is not null);
    }

    [Theory]
    [InlineData(212, "opened 3 h 32 min ago and closes in 2 h 58 min")]
    [InlineData(390, "The market is closed")]
    public void TellsTheTraderHowMuchTimeIsLeft(int minutesOpen, string expected)
    {
        var opened = DateTimeOffset.FromUnixTimeSeconds(Minutes()[0].Time);
        Assert.Contains(expected, DayTrader.DescribeClock(opened, opened.AddMinutes(390), opened.AddMinutes(minutesOpen)));
    }

    [Fact]
    public void NoTradeNeverCarriesPrices()
    {
        var plan = DayTrader.Check(Answer("None", 100, 98, 104), Chart()).Plan!;
        Assert.Equal(("none", null, null), (plan.Decision, plan.Entry, plan.RewardToRisk));
    }

    [Fact]
    public async Task GetsOneChanceToCorrectABadPlan()
    {
        var model = new FakeModel(messages => Reply(messages.Count == 2 ? Answer("long", 100, 99, 104) : Answer("long", 100, 98, 104)));

        var run = await Run(model, [Post(1, 1, "$ABC people like this one", "Bullish")]);

        Assert.Equal(("done", 98), (run.Status, run.Plan!.Stop));
        Assert.Equal(2, model.Requests.Count);
        Assert.Contains("breaks a hard rule: The stop is only 1.00", model.Requests[1][3].Text);

        model = new FakeModel(_ => Reply(Answer("long", 100, 99, 104)));
        run = await Run(model, []);
        Assert.Equal(("failed", null), (run.Status, run.Plan));
        Assert.Equal(2, model.Requests.Count);
    }

    [Fact]
    public async Task LogsOnlyThePostsTheAgentReads()
    {
        var progress = new FakeProgress<DayTraderRun>();
        CrowdPost[] posts =
        [
            new(1, DateTimeOffset.UtcNow.AddMinutes(-3), "$ABC people like this one", "Bullish", 1),
            new(2, DateTimeOffset.UtcNow.AddMinutes(-4), "$ABC 🚀", null, 1),
        ];

        await Run(new FakeModel(_ => Reply(Answer("none", null, null, null))), posts, null, progress);

        Assert.Equal("- 3 min ago [Bullish]: $ABC people like this one", Assert.Single(progress.Log, line => line.Kind == "posts").Text);
    }

    [Fact]
    public async Task NeedsTheCrowdUnlessPostsArePasted()
    {
        var model = new FakeModel(_ => Reply(Answer("none", null, null, null)));

        var run = await Run(model, null);
        Assert.Equal("StockTwits couldn't be read. Try again later, or paste some posts.", run.Error);
        Assert.Empty(model.Requests);

        var progress = new FakeProgress<DayTraderRun>();
        run = await Run(model, null, "Big news from the CEO", progress);
        Assert.Contains(("Pasted from X", "posts", "Big news from the CEO"), progress.Log);
        Assert.Equal("done", run.Status);
        Assert.Contains("Big news from the CEO", model.Requests[0][1].Text);
        Assert.Contains("StockTwits: unavailable.", model.Requests[0][1].Text);
    }

    private static Task<DayTraderRun> Run(FakeModel model, CrowdPost[]? posts, string? pasted = null, FakeProgress<DayTraderRun>? progress = null)
    {
        var quotes = new FakeQuotes { Intraday = new(new(2026, 12, 28), Minutes(), DateTimeOffset.UtcNow) };
        var trader = new DayTrader(Fakes.Briefing(), new FakeData(), quotes, new FakeCrowd(posts), Fakes.Model(model), NullLogger<DayTrader>.Instance);
        var run = new DayTraderRun("ABC", "running", 100, true, DateTimeOffset.UtcNow, null, null, pasted is not null, null, null);
        return trader.RunAsync(new("ABC", "XNYS"), run, pasted, progress ?? new(), default);
    }

    private static CrowdPost Post(long author, double minutesAgo, string text, string? tag, int tickers = 1) =>
        new(author, Now.AddMinutes(-minutesAgo), text, tag, tickers);

    private static MinuteCandle[] Minutes() =>
        [.. Enumerable.Range(0, 120).Select(i => new MinuteCandle(1798468200 + i * 60, 100, 101, 99, 100, 1000))];

    private static DayChart Chart() => DayChart.From(Minutes());

    private static DayTrader.Answer Answer(string decision, double? entry, double? stop, double? target) =>
        new(decision, "Mixed", "People are split.", "Flat day.", "unclear", entry, stop, target, "Clear level.", "A close below it.");

    private static ChatResponseUpdate[] Reply(DayTrader.Answer answer) =>
        [new(ChatRole.Assistant, System.Text.Json.JsonSerializer.Serialize(answer, System.Text.Json.JsonSerializerOptions.Web))];

    private sealed class FakeCrowd(CrowdPost[]? posts) : ICrowdSource
    {
        public Task<IReadOnlyList<CrowdPost>> GetPostsAsync(string ticker, CancellationToken cancellationToken) =>
            posts is null ? throw new HttpRequestException("blocked") : Task.FromResult<IReadOnlyList<CrowdPost>>(posts);
    }

    private sealed class StubHandler(Func<HttpRequestMessage, string> reply) : HttpMessageHandler
    {
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken) =>
            Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK) { Content = new StringContent(reply(request), Encoding.UTF8, "application/json") });
    }
}

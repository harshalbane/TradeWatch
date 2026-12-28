using System.Globalization;
using System.Net;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;

namespace TradeWatch.Service;

/// <summary>One public post about a ticker. Tag is "Bullish" or "Bearish" if its author chose one.</summary>
internal sealed record CrowdPost(long Author, DateTimeOffset At, string Text, string? Tag, int TickerCount);

/// <summary>
/// The crowd after spam and old posts are removed. Bullish and Bearish count people by their latest tag, not posts.
/// The recent counts cover the newer half of the posts, to show whether the mood is shifting.
/// </summary>
public sealed record CrowdMood(int Read, int Kept, int People, int Bullish, int Bearish, int RecentBullish, int RecentBearish,
    DateTimeOffset? From, DateTimeOffset? To);

/// <summary>Reads recent public posts from StockTwits.</summary>
internal interface ICrowdSource
{
    Task<IReadOnlyList<CrowdPost>> GetPostsAsync(string ticker, CancellationToken cancellationToken);
}

internal sealed class StockTwits(HttpClient http) : ICrowdSource
{
    private const int Pages = 3;

    private sealed record Page(Cursor? Cursor, Message[]? Messages);
    private sealed record Cursor(bool More, long? Max);
    private sealed record Message(string? Body, [property: JsonPropertyName("created_at")] DateTimeOffset CreatedAt, User? User,
        Entities? Entities, JsonElement[]? Symbols);
    private sealed record User(long Id);
    private sealed record Entities(Sentiment? Sentiment);
    private sealed record Sentiment(string? Basic);

    public async Task<IReadOnlyList<CrowdPost>> GetPostsAsync(string ticker, CancellationToken cancellationToken)
    {
        var posts = new List<CrowdPost>();
        long? before = null;
        for (var i = 0; i < Pages; i++)
        {
            var page = await http.GetFromJsonAsync<Page>($"streams/symbol/{ticker}.json" + (before is null ? "" : $"?max={before}"), cancellationToken);
            posts.AddRange((page?.Messages ?? []).Where(message => message is { Body: not null, User: not null }).Select(message =>
                new CrowdPost(message.User!.Id, message.CreatedAt, WebUtility.HtmlDecode(message.Body!), message.Entities?.Sentiment?.Basic,
                    message.Symbols?.Length ?? 0)));
            if (page?.Cursor is not { More: true, Max: { } next }) break;
            before = next;
        }
        return posts;
    }
}

/// <summary>Removes noise from posts and counts the mood in code, so the AI doesn't have to guess it.</summary>
internal static partial class Crowd
{
    private const int MaxTickers = 4;
    private const int MinLetters = 10;
    private const int MaxLength = 280;
    private const int MaxPerPerson = 3;
    private static readonly TimeSpan MaxAge = TimeSpan.FromHours(24);

    public static (CrowdMood Mood, CrowdPost[] Posts) Filter(IReadOnlyList<CrowdPost> posts, DateTimeOffset now)
    {
        var seen = new HashSet<string>();
        var perPerson = new Dictionary<long, int>();
        var kept = posts.OrderByDescending(post => post.At)
            .Where(post => now - post.At <= MaxAge && post.TickerCount <= MaxTickers
                && Noise().Replace(post.Text, "").Length >= MinLetters
                && seen.Add(Symbols().Replace(post.Text.ToLowerInvariant(), ""))
                && (perPerson[post.Author] = perPerson.GetValueOrDefault(post.Author) + 1) <= MaxPerPerson)
            .Select(post => post with { Text = Shorten(post.Text) }).ToArray();

        var (bullish, bearish) = Count(kept);
        var (recentBullish, recentBearish) = Count(kept[..((kept.Length + 1) / 2)]);
        return (new(posts.Count, kept.Length, kept.Select(post => post.Author).Distinct().Count(), bullish, bearish,
            recentBullish, recentBearish, kept.LastOrDefault()?.At, kept.FirstOrDefault()?.At), kept);
    }

    public static string Describe(CrowdMood mood, CrowdPost[] posts, DateTimeOffset now)
    {
        if (posts.Length == 0) return "StockTwits: no usable posts in the last 24 hours. The crowd is quiet.";
        var text = new StringBuilder()
            .AppendLine(CultureInfo.InvariantCulture, $"StockTwits: {mood.Kept} usable posts from {mood.People} people over the last {(now - mood.From!.Value).TotalHours:0.0} hours. {mood.Read - mood.Kept} spam, empty, repeated or old posts were removed.")
            .AppendLine($"People who tagged their latest view: {mood.Bullish} bullish, {mood.Bearish} bearish. In the newer half of the posts: {mood.RecentBullish} bullish, {mood.RecentBearish} bearish.")
            .AppendLine("Posts, newest first:")
            .AppendLine(List(posts, now));
        return text.ToString();
    }

    /// <summary>Lists posts one per line, for both the prompt and the debug log.</summary>
    public static string List(CrowdPost[] posts, DateTimeOffset now) => string.Join('\n', posts.Select(post => string.Create(
        CultureInfo.InvariantCulture, $"- {(now - post.At).TotalMinutes:0} min ago{(post.Tag is null ? "" : $" [{post.Tag}]")}: {post.Text}")));

    private static (int Bullish, int Bearish) Count(CrowdPost[] newestFirst)
    {
        var tags = newestFirst.Where(post => post.Tag is not null).DistinctBy(post => post.Author).Select(post => post.Tag).ToArray();
        return (tags.Count(tag => tag == "Bullish"), tags.Count(tag => tag == "Bearish"));
    }

    private static string Shorten(string text)
    {
        var line = Whitespace().Replace(text, " ").Trim();
        return line.Length > MaxLength ? line[..MaxLength] + "…" : line;
    }

    [GeneratedRegex(@"\$[\w.]+|https?://\S+|[^\p{L}]")]
    private static partial Regex Noise();
    [GeneratedRegex(@"\W+")]
    private static partial Regex Symbols();
    [GeneratedRegex(@"\s+")]
    private static partial Regex Whitespace();
}

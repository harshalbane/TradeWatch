using System.Text;

namespace TradeWatch.Service;

/// <summary>What one investor does in a round, as written by the AI. Nothing in it is trusted until SwarmDiscussion checks it.</summary>
internal sealed record SwarmMove(int Investor, string? Action, int? ReplyTo, string? Text, int[]? Likes, string? Stance, int? SwayedBy);

/// <summary>The investors, their posts and the rules of the simulated discussion. It has no AI in it.</summary>
internal sealed class SwarmDiscussion(IEnumerable<SwarmInvestor> investors, Random random)
{
    private const int MaxPostLength = 280;
    private const int NewestShown = 16;
    private const int PopularShown = 8;
    private const int MaxLikes = 2;

    private readonly SwarmInvestor[] investors = [.. investors];
    private readonly List<SwarmPost> posts = [];

    public SwarmInvestor[] Investors => [.. investors];
    public SwarmPost[] Posts => [.. posts];

    /// <summary>Everyone gives a first reaction. After that, busy people show up more often than quiet ones.</summary>
    public int[] PickActive() => [.. investors.Where(investor => investor.Stance is null || random.NextDouble() < investor.Activity switch
    {
        "often" => 0.9,
        "rarely" => 0.3,
        _ => 0.6,
    }).Select(investor => investor.Id)];

    /// <summary>Applies the parts of each move that follow the rules. Returns how many moves broke one.</summary>
    public int Apply(int round, IReadOnlyCollection<int> active, IEnumerable<SwarmMove> moves)
    {
        // Replies, likes and changed minds can only point at posts people could see when the round began.
        var visible = posts.Count;
        var moved = new HashSet<int>();
        var rejected = 0;
        foreach (var move in moves)
        {
            var stance = move.Stance?.Trim().ToLowerInvariant();
            if (!active.Contains(move.Investor) || stance is not ("bullish" or "bearish" or "neutral") || !moved.Add(move.Investor))
            {
                rejected++;
                continue;
            }
            var valid = true;
            var before = investors[move.Investor];
            if (before.Stance is null)
            {
                investors[move.Investor] = before with { FirstStance = stance, Stance = stance };
            }
            else if (before.Stance != stance)
            {
                // Only a post can change a mind, so every shift in the mood can be traced to an argument.
                if (Other(move.SwayedBy) is { } convincing)
                {
                    investors[move.Investor] = before with { Stance = stance };
                    posts[convincing] = posts[convincing] with { Convinced = [.. posts[convincing].Convinced, move.Investor] };
                }
                else
                {
                    valid = false;
                }
            }

            foreach (var liked in (move.Likes ?? []).Distinct().Select(id => Other(id)).OfType<int>().Take(MaxLikes))
            {
                posts[liked] = posts[liked] with { Likes = posts[liked].Likes + 1 };
            }

            var text = move.Text?.ReplaceLineEndings(" ").Trim();
            switch (move.Action?.Trim().ToLowerInvariant())
            {
                case "none":
                    break;
                case "post" when !string.IsNullOrEmpty(text):
                    posts.Add(new(posts.Count, move.Investor, round, Shorten(text), null, 0, []));
                    break;
                case "reply" when !string.IsNullOrEmpty(text) && Other(move.ReplyTo) is { } parent:
                    posts.Add(new(posts.Count, move.Investor, round, Shorten(text), parent, 0, []));
                    break;
                default:
                    valid = false;
                    break;
            }
            if (!valid) rejected++;

            int? Other(int? post) => post is { } id && id >= 0 && id < visible && posts[id].Investor != move.Investor ? id : null;
        }
        return rejected;
    }

    public SwarmRound Count(int round, int active, string? problem) => new(round, active,
        investors.Count(investor => investor.Stance == "bullish"), investors.Count(investor => investor.Stance == "bearish"),
        investors.Count(investor => investor.Stance == "neutral"), problem);

    /// <summary>Lists the newest and most popular posts, so the prompt doesn't grow every round.</summary>
    public string DescribeFeed()
    {
        if (posts.Count == 0) return "Nobody has posted yet.";
        var replies = posts.Where(post => post.ReplyTo is not null).CountBy(post => post.ReplyTo!.Value).ToDictionary();
        var popular = posts.OrderByDescending(post => post.Likes + post.Convinced.Length + replies.GetValueOrDefault(post.Id)).Take(PopularShown);
        var text = new StringBuilder();
        foreach (var post in posts.TakeLast(NewestShown).Union(popular).OrderBy(post => post.Id))
        {
            var author = investors[post.Investor];
            text.Append($"#{post.Id} {author.Name} ({author.Kind})");
            if (post.ReplyTo is { } parent) text.Append($", replying to #{parent}");
            if (post.Likes > 0) text.Append($", {post.Likes} likes");
            text.AppendLine($": {post.Text}");
        }
        return text.ToString();
    }

    private static string Shorten(string text) => text.Length > MaxPostLength ? text[..MaxPostLength] + "…" : text;
}

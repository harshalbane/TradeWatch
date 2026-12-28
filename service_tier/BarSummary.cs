using System.Globalization;
using System.Text;

namespace TradeWatch.Service;

internal static class BarSummary
{
    private const int MaxDailyRows = 70;

    /// <summary>Describes bars compactly for the AI, switching to weekly candles when daily ones would be too long.</summary>
    public static string Describe(IReadOnlyList<Bar> bars)
    {
        if (bars.Count == 0) return "No stored bars.";

        var weekly = bars.Count > MaxDailyRows;
        var text = new StringBuilder(Summarize(bars)).AppendLine()
            .AppendLine($"{(weekly ? "week starting" : "date")},open,high,low,close,volume");
        foreach (var bar in weekly ? ToWeekly(bars) : bars)
        {
            text.AppendLine(CultureInfo.InvariantCulture,
                $"{bar.Date:yyyy-MM-dd},{bar.Open:F2},{bar.High:F2},{bar.Low:F2},{bar.Close:F2},{bar.Volume}");
        }
        return text.ToString();
    }

    /// <summary>Gives the dates, change, high and low without the candles.</summary>
    public static string Summarize(IReadOnlyList<Bar> bars)
    {
        if (bars.Count == 0) return "No stored bars.";
        var high = bars.MaxBy(bar => bar.High)!;
        var low = bars.MinBy(bar => bar.Low)!;
        var change = (bars[^1].Close - bars[0].Close) / bars[0].Close * 100;
        return string.Create(CultureInfo.InvariantCulture, $"{bars[0].Date:yyyy-MM-dd} to {bars[^1].Date:yyyy-MM-dd}, close-to-close change {change:F2}%\n")
            + string.Create(CultureInfo.InvariantCulture, $"High {high.High:F2} on {high.Date:yyyy-MM-dd}, low {low.Low:F2} on {low.Date:yyyy-MM-dd}");
    }

    private static IEnumerable<Bar> ToWeekly(IEnumerable<Bar> bars) =>
        bars.GroupBy(bar => bar.Date.AddDays(-(((int)bar.Date.DayOfWeek + 6) % 7)))
            .Select(week => new Bar(week.Key, week.First().Open, week.Max(bar => bar.High), week.Min(bar => bar.Low),
                week.Last().Close, week.Sum(bar => bar.Volume)));
}

using System.Globalization;
using System.Text;

namespace TradeWatch.Service;

/// <summary>Day-trading figures calculated from one session's minute candles.</summary>
internal sealed record DayChart(double Price, double Open, double High, double Low, double? Vwap, double OpeningHigh, double OpeningLow,
    double TypicalRange, double? RecentVolumeRatio, MinuteCandle[] FiveMinute)
{
    private const int OpeningMinutes = 30;
    private const int RecentMinutes = 15;
    private const int ShownCandles = 18;

    public static DayChart From(MinuteCandle[] minutes)
    {
        var opening = minutes.TakeWhile(candle => candle.Time < minutes[0].Time + OpeningMinutes * 60).ToArray();
        var volume = minutes.Sum(candle => (double)candle.Volume);
        var five = minutes.GroupBy(candle => candle.Time / 300).Select(group => new MinuteCandle(group.Key * 300, group.First().Open,
            group.Max(candle => candle.High), group.Min(candle => candle.Low), group.Last().Close, group.Sum(candle => candle.Volume))).ToArray();
        // The newest minute is usually still filling in, so its volume would look low.
        var finished = minutes[..^1];
        var recent = finished.TakeLast(RecentMinutes).ToArray();
        return new(minutes[^1].Close, minutes[0].Open, minutes.Max(candle => candle.High), minutes.Min(candle => candle.Low),
            volume > 0 ? minutes.Sum(candle => (candle.High + candle.Low + candle.Close) / 3 * candle.Volume) / volume : null,
            opening.Max(candle => candle.High), opening.Min(candle => candle.Low),
            five.TakeLast(12).Average(candle => candle.High - candle.Low),
            finished.Length > RecentMinutes && volume > 0
                ? recent.Average(candle => (double)candle.Volume) / finished.Average(candle => (double)candle.Volume) : null,
            five);
    }

    public string Describe(DateOnly session, Bar? previousDay)
    {
        var text = new StringBuilder()
            .AppendLine(CultureInfo.InvariantCulture, $"Session {session:yyyy-MM-dd}: price {Price:0.00}, open {Open:0.00}, high {High:0.00}, low {Low:0.00}")
            .AppendLine(Vwap is { } vwap ? $"VWAP: {Compare(vwap)}" : "VWAP: unavailable because there is no volume data")
            .AppendLine(CultureInfo.InvariantCulture, $"First 30 minutes: high {OpeningHigh:0.00}, low {OpeningLow:0.00}. The price is {(Price > OpeningHigh ? "above that range" : Price < OpeningLow ? "below that range" : "inside that range")}.")
            .AppendLine(CultureInfo.InvariantCulture, $"Typical five-minute candle over the last hour: {TypicalRange:0.00} from high to low");
        if (RecentVolumeRatio is { } ratio)
        {
            text.AppendLine(CultureInfo.InvariantCulture, $"Volume in the last {RecentMinutes} minutes: {ratio:0.0} times today's average minute, which is {(ratio < 0.7 ? "low" : ratio > 1.3 ? "high" : "about average")}");
        }
        if (previousDay is { } day)
        {
            text.AppendLine(CultureInfo.InvariantCulture, $"Previous day ({day.Date:yyyy-MM-dd}): high {Compare(day.High)}, low {Compare(day.Low)}, close {Compare(day.Close)}");
        }
        text.AppendLine("Latest five-minute candles (UTC time,open,high,low,close,volume):");
        foreach (var candle in FiveMinute.TakeLast(ShownCandles))
        {
            text.AppendLine(CultureInfo.InvariantCulture, $"{DateTimeOffset.FromUnixTimeSeconds(candle.Time):HH:mm},{candle.Open:0.00},{candle.High:0.00},{candle.Low:0.00},{candle.Close:0.00},{candle.Volume}");
        }
        return text.ToString();
    }

    private string Compare(double level)
    {
        var gap = (Price - level) / level * 100;
        return string.Create(CultureInfo.InvariantCulture, $"{level:0.00} (the price is {Math.Abs(gap):0.00}% {(gap >= 0 ? "above" : "below")} it)");
    }
}

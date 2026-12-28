namespace TradeWatch.Service.Tests;

public class BarSummaryTests
{
    [Fact]
    public void LongPeriodsBecomeWeeklyCandles()
    {
        var monday = new DateOnly(2026, 1, 5);
        var days = Enumerable.Range(0, 15 * 7).Select(offset => monday.AddDays(offset))
            .Where(day => day.DayOfWeek is not (DayOfWeek.Saturday or DayOfWeek.Sunday))
            .Select((day, i) => new Bar(day, 100 + i, 102 + i, 99 + i, 101 + i, 10)).ToArray();

        var lines = BarSummary.Describe(days).Split('\n', StringSplitOptions.RemoveEmptyEntries);

        Assert.StartsWith("2026-01-05 to 2026-04-17, close-to-close change 73.27%", lines[0]);
        Assert.Equal("High 176.00 on 2026-04-17, low 99.00 on 2026-01-05", lines[1].Trim());
        Assert.Equal(15, lines.Length - 3);
        Assert.Equal("2026-01-05,100.00,106.00,99.00,105.00,50", lines[3].Trim());
    }
}

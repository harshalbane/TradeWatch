using System.Text.Json;
using Microsoft.Extensions.Caching.Hybrid;

namespace TradeWatch.Service;

/// <summary>One daily OHLCV bar labeled with its exchange-local session date.</summary>
internal sealed record Bar(DateOnly Date, double Open, double High, double Low, double Close, long Volume);

/// <summary>A technical or candlestick signal computed from stored bars.</summary>
internal sealed record Signal(string Type, string Icon, bool? Bullish, string Value, string Short,
    string Explanation, string Action);

/// <summary>Technical signals and the latest close in the requested period.</summary>
internal sealed record SignalsResponse(Signal[] Signals, double CurrentPrice);

internal sealed class DataServiceClient(HttpClient http)
{
    private static readonly JsonSerializerOptions JsonOptions = new(JsonSerializerDefaults.Web)
    {
        RespectRequiredConstructorParameters = true,
    };

    public async Task<T> GetAsync<T>(string resource, string ticker, string mic, string period,
        CancellationToken cancellationToken) where T : class
    {
        using var response = await http.GetAsync(
            $"{resource}/{ticker}?mic={mic}&period={period}&interval=1d", cancellationToken);
        response.EnsureSuccessStatusCode();
        return await response.Content.ReadFromJsonAsync<T>(JsonOptions, cancellationToken)
            ?? throw new JsonException("The data service returned a null response.");
    }
}

internal interface IMarketData
{
    ValueTask<Bar[]> GetBarsAsync(string ticker, string mic, string period, CancellationToken cancellationToken);
    ValueTask<SignalsResponse> GetSignalsAsync(string ticker, string mic, string period, CancellationToken cancellationToken);
}

internal sealed class CachedMarketData(DataServiceClient client, HybridCache cache) : IMarketData
{
    private static readonly HybridCacheEntryOptions Options = new()
    {
        Expiration = TimeSpan.FromMinutes(1),
        LocalCacheExpiration = TimeSpan.FromMinutes(1),
    };

    public ValueTask<Bar[]> GetBarsAsync(string ticker, string mic, string period, CancellationToken cancellationToken) =>
        GetAsync<Bar[]>("bars", ticker, mic, period, cancellationToken);

    public ValueTask<SignalsResponse> GetSignalsAsync(string ticker, string mic, string period, CancellationToken cancellationToken) =>
        GetAsync<SignalsResponse>("signals", ticker, mic, period, cancellationToken);

    public static string Tag(string ticker, string mic) => $"daily:{mic}:{ticker}";

    private ValueTask<T> GetAsync<T>(string resource, string ticker, string mic, string period,
        CancellationToken cancellationToken) where T : class =>
        cache.GetOrCreateAsync($"{resource}:1d:{mic}:{ticker}:{period}",
            async token => await client.GetAsync<T>(resource, ticker, mic, period, token),
            Options, [Tag(ticker, mic)], cancellationToken);
}

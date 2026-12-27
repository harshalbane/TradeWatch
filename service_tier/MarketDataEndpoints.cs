using System.Net;
using System.Text.Json;
using System.Text.RegularExpressions;
using Microsoft.AspNetCore.Http.HttpResults;

namespace TradeWatch.Service;

internal static class MarketDataEndpoints
{
    /// <summary>A user-facing description of a failed market-data request.</summary>
    internal sealed record ApiError(string Detail);

    public static void MapMarketData(this WebApplication app)
    {
        Map<Bar[]>("bars", "Get stored daily bars", "Returns exchange-local daily OHLCV bars, oldest first.",
            (data, ticker, mic, period, token) => data.GetBarsAsync(ticker, mic, period, token));
        Map<SignalsResponse>("signals", "Get technical signals", "Calculates signals from the selected period of stored daily bars.",
            (data, ticker, mic, period, token) => data.GetSignalsAsync(ticker, mic, period, token));

        void Map<T>(string resource, string summary, string description,
            Func<IMarketData, string, string, string, CancellationToken, ValueTask<T>> load)
        {
            app.MapGet($"/{resource}/{{ticker}}", async Task<Results<Ok<T>, JsonHttpResult<ApiError>>> (
                string ticker, IMarketData data, CancellationToken cancellationToken,
                string mic = "XNGS", string period = "3mo", string interval = "1d") =>
            {
                ticker = ticker.ToUpperInvariant();
                mic = mic.ToUpperInvariant();
                if (!Regex.IsMatch(ticker, @"\A[A-Z0-9][A-Z0-9.-]{0,23}\z")
                    || !Regex.IsMatch(mic, @"\A[A-Z0-9]{4}\z")
                    || period is not ("1mo" or "3mo" or "6mo" or "1y")
                    || interval != "1d")
                {
                    return Error("Invalid ticker, MIC, period, or interval.", 422);
                }

                try
                {
                    return TypedResults.Ok(await load(data, ticker, mic, period, cancellationToken));
                }
                catch (HttpRequestException ex) when (ex.StatusCode == HttpStatusCode.NotFound)
                {
                    return Error(resource == "bars"
                        ? "No stored bars for the requested ticker, exchange, and period."
                        : "Not enough stored bars for signals in the requested ticker, exchange, and period (need at least 20).", 404);
                }
                catch (OperationCanceledException ex) when (!cancellationToken.IsCancellationRequested)
                {
                    app.Logger.LogWarning(ex, "Data service timed out loading {Resource} for {Ticker} on {Mic}.", resource, ticker, mic);
                    return Error("Data service timed out.", 504);
                }
                catch (Exception ex) when (ex is HttpRequestException or JsonException)
                {
                    app.Logger.LogWarning(ex, "Could not load {Resource} from the data service for {Ticker} on {Mic}.", resource, ticker, mic);
                    return Error($"Could not load {resource} from the data service.", 502);
                }
            })
            .WithName($"Get-{resource}")
            .WithSummary(summary)
            .WithDescription(description)
            .Produces<ApiError>(404)
            .Produces<ApiError>(422)
            .Produces<ApiError>(502)
            .Produces<ApiError>(504);
        }
    }

    private static JsonHttpResult<ApiError> Error(string detail, int status) =>
        TypedResults.Json(new ApiError(detail), statusCode: status);
}

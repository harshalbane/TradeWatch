using Microsoft.AspNetCore.Http.HttpResults;

namespace TradeWatch.Service;

internal static class QuoteEndpoints
{
    public static void MapQuotes(this WebApplication app)
    {
        app.MapGet("/quote/{ticker}", Results<Ok<QuoteResponse>, ProblemHttpResult> (
            string ticker, QuotePoller poller, HttpContext context, string? mic = null) =>
        {
            context.Response.Headers.CacheControl = "no-store";
            if (!QuoteInstrument.TryCreate(ticker, mic, out var instrument))
            {
                return TypedResults.Problem(statusCode: 404, detail: "No open dashboard is watching this ticker.");
            }
            var (isWatched, quote) = poller.GetQuote(instrument);
            if (!isWatched)
            {
                return TypedResults.Problem(statusCode: 404, detail: "No open dashboard is watching this ticker.");
            }
            if (quote is null)
            {
                return TypedResults.Problem(statusCode: 503, detail: "No recently checked quote is available.");
            }
            return TypedResults.Ok(quote);
        })
        .WithName("GetLiveQuote")
        .WithSummary("Get the latest background-polled quote")
        .WithDescription("Returns the last quote for a ticker an open dashboard is watching; does not call the provider.")
        .ProducesProblem(404)
        .ProducesProblem(503);
    }
}

using Microsoft.AspNetCore.SignalR;

namespace TradeWatch.Service;

/// <summary>Live market events sent to connected dashboard clients.</summary>
public interface IQuoteUpdates
{
    /// <summary>Reports the latest state of the ticker this connection is watching.</summary>
    Task SnapshotUpdated(MarketSnapshot snapshot);
}

internal sealed class QuoteHub(QuotePoller poller) : Hub<IQuoteUpdates>
{
    /// <summary>Watches one ticker per connection. The background worker does the fetching.</summary>
    public MarketSnapshot Watch(string ticker, string? mic) =>
        QuoteInstrument.TryCreate(ticker, mic, out var instrument)
            ? poller.Watch(Context.ConnectionId, instrument)
            : throw new HubException("Invalid ticker or exchange.");

    public override Task OnDisconnectedAsync(Exception? exception)
    {
        poller.Unwatch(Context.ConnectionId);
        return base.OnDisconnectedAsync(exception);
    }
}

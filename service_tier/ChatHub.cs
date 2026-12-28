using Microsoft.AspNetCore.SignalR;

namespace TradeWatch.Service;

internal sealed class ChatHub(TickerChat chat) : Hub
{
    /// <summary>Streams an answer about one ticker. Stopping the stream cancels the AI request.</summary>
    public IAsyncEnumerable<ChatChunk> Ask(string ticker, string? mic, ChatTurn[] turns, CancellationToken cancellationToken) =>
        QuoteInstrument.TryCreate(ticker, mic, out var instrument)
            ? chat.Ask(instrument, turns, cancellationToken)
            : throw new HubException("Invalid ticker or exchange.");
}

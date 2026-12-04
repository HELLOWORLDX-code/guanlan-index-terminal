using GuanlanDesktop.Models;

namespace GuanlanDesktop.Services;

/// <summary>
/// Local, deterministic point-in-time backtest calculation.  It never reads a database or source
/// itself.  Its only accepted strategy is the published valuation-position rule: buy when the
/// same-definition formal position is at or below the caller's threshold, then enter on the next
/// available market session and hold for a fixed 1/3/5-year trading-session horizon.
/// </summary>
public static class PointInTimeBacktestEngine
{
    public const string MethodVersion = "pit-valuation-backtest.v1";
    private static readonly HashSet<int> AllowedHoldingSessions = [252, 756, 1260];

    public static PointInTimeBacktestResult TryCalculate(PointInTimeBacktestRequest request)
    {
        ArgumentNullException.ThrowIfNull(request);
        if (!request.IsFormalValuationEligible)
        {
            return Restricted("正式估值门禁未关闭");
        }

        if (string.IsNullOrWhiteSpace(request.CanonicalId)
            || request.CanonicalId.Contains("930903", StringComparison.Ordinal)
            || string.IsNullOrWhiteSpace(request.ModelVersion)
            || !IsSha256(request.DefinitionLineageDigest)
            || string.IsNullOrWhiteSpace(request.PriceDefinitionId)
            || !AllowedHoldingSessions.Contains(request.HoldingSessions)
            || request.BuyAtOrBelowPosition is < 0d or > 100d
            || request.MinimumCompletedTrades is < 1 or > 500
            || request.Signals is null
            || request.MarketPoints is null)
        {
            return Restricted("回测参数或身份门禁无效");
        }

        var prices = request.MarketPoints.OrderBy(point => point.Date).ToArray();
        if (prices.Length <= request.HoldingSessions)
        {
            return Restricted("可验证价格历史不足");
        }

        for (var index = 0; index < prices.Length; index++)
        {
            if (prices[index].Date > request.AsOfDate
                || !double.IsFinite(prices[index].Close)
                || prices[index].Close <= 0d
                || (index > 0 && prices[index - 1].Date >= prices[index].Date))
            {
                return Restricted("价格序列日期或数值无效");
            }
        }

        var signals = request.Signals.OrderBy(signal => signal.Date).ToArray();
        var signalDates = new HashSet<DateOnly>();
        foreach (var signal in signals)
        {
            if (!signalDates.Add(signal.Date)
                || signal.Date > request.AsOfDate
                || !double.IsFinite(signal.PositionScore)
                || signal.PositionScore is < 0d or > 100d
                || !string.Equals(signal.ModelVersion, request.ModelVersion, StringComparison.Ordinal)
                || !string.Equals(signal.DefinitionLineageDigest, request.DefinitionLineageDigest, StringComparison.Ordinal))
            {
                return Restricted("估值信号日期、模型或口径不一致");
            }
        }

        var trades = new List<(PointInTimeBacktestTrade Trade, int EntryIndex, int ExitIndex)>();
        var firstAvailableEntry = 0;
        foreach (var signal in signals.Where(signal => signal.PositionScore <= request.BuyAtOrBelowPosition))
        {
            var entryIndex = Array.FindIndex(prices, firstAvailableEntry, price => price.Date > signal.Date);
            if (entryIndex < 0 || entryIndex + request.HoldingSessions >= prices.Length)
            {
                continue;
            }

            var exitIndex = entryIndex + request.HoldingSessions;
            var tradeReturn = (prices[exitIndex].Close / prices[entryIndex].Close) - 1d;
            if (!double.IsFinite(tradeReturn))
            {
                return Restricted("回测收益数值无效");
            }

            trades.Add((
                new PointInTimeBacktestTrade(signal.Date, prices[entryIndex].Date, prices[exitIndex].Date, tradeReturn),
                entryIndex,
                exitIndex));
            // A later signal cannot overlap an open holding interval.  It may signal on the exit
            // date but can only enter on the next session because execution is strictly after it.
            firstAvailableEntry = exitIndex + 1;
        }

        if (trades.Count < request.MinimumCompletedTrades)
        {
            return Restricted("完成样本不足");
        }

        var tradeReturns = trades.Select(item => item.Trade.Return).ToArray();
        var averageReturn = tradeReturns.Average();
        var winRate = tradeReturns.Count(value => value > 0d) * 100d / tradeReturns.Length;
        var equity = BuildDailyEquity(prices, trades);
        var maximumDrawdown = CalculateMaximumDrawdown(equity);
        var annualizedReturn = CalculateAnnualizedReturn(equity);
        var sharpe = CalculateSharpe(equity);
        if (!double.IsFinite(averageReturn)
            || !double.IsFinite(winRate)
            || maximumDrawdown is not { } drawdown
            || annualizedReturn is not { } annualized
            || sharpe is not { } sharpeRatio)
        {
            return Restricted("回测统计量不足或无效");
        }

        return new PointInTimeBacktestResult(
            true,
            trades.Count,
            Math.Round(averageReturn * 100d, 2, MidpointRounding.AwayFromZero),
            Math.Round(winRate, 2, MidpointRounding.AwayFromZero),
            Math.Round(annualized * 100d, 2, MidpointRounding.AwayFromZero),
            Math.Round(drawdown * 100d, 2, MidpointRounding.AwayFromZero),
            Math.Round(sharpeRatio, 2, MidpointRounding.AwayFromZero),
            trades.Select(item => item.Trade).ToArray(),
            $"点时回测已完成：{trades.Count} 个不重叠样本（{MethodVersion}）",
            string.Empty);
    }

    private static IReadOnlyList<double> BuildDailyEquity(
        IReadOnlyList<PointInTimeMarketPoint> prices,
        IReadOnlyList<(PointInTimeBacktestTrade Trade, int EntryIndex, int ExitIndex)> trades)
    {
        var equity = new List<double>();
        var cash = 1d;
        var shares = 0d;
        var tradeIndex = 0;
        var firstIndex = trades[0].EntryIndex;
        var lastIndex = trades[^1].ExitIndex;

        for (var index = firstIndex; index <= lastIndex; index++)
        {
            if (tradeIndex < trades.Count && index == trades[tradeIndex].EntryIndex)
            {
                shares = cash / prices[index].Close;
                cash = 0d;
            }

            var markedEquity = shares > 0d ? shares * prices[index].Close : cash;
            if (tradeIndex < trades.Count && index == trades[tradeIndex].ExitIndex)
            {
                cash = markedEquity;
                shares = 0d;
            }

            equity.Add(markedEquity);
            if (tradeIndex < trades.Count && index == trades[tradeIndex].ExitIndex)
            {
                tradeIndex++;
            }
        }

        return equity;
    }

    private static double? CalculateMaximumDrawdown(IReadOnlyList<double> equity)
    {
        var peak = equity[0];
        var maximumDrawdown = 0d;
        foreach (var value in equity)
        {
            peak = Math.Max(peak, value);
            maximumDrawdown = Math.Max(maximumDrawdown, 1d - (value / peak));
        }

        return double.IsFinite(maximumDrawdown) ? maximumDrawdown : null;
    }

    private static double? CalculateAnnualizedReturn(IReadOnlyList<double> equity)
    {
        if (equity.Count < 2 || equity[0] <= 0d || equity[^1] <= 0d)
        {
            return null;
        }

        var years = (equity.Count - 1d) / 252d;
        var annualized = Math.Pow(equity[^1] / equity[0], 1d / years) - 1d;
        return double.IsFinite(annualized) ? annualized : null;
    }

    private static double? CalculateSharpe(IReadOnlyList<double> equity)
    {
        if (equity.Count < 3)
        {
            return null;
        }

        var returns = new double[equity.Count - 1];
        for (var index = 1; index < equity.Count; index++)
        {
            returns[index - 1] = (equity[index] / equity[index - 1]) - 1d;
        }

        var average = returns.Average();
        var variance = returns.Sum(value => Math.Pow(value - average, 2d)) / (returns.Length - 1d);
        var deviation = Math.Sqrt(variance);
        if (!double.IsFinite(deviation) || deviation <= 0d)
        {
            return null;
        }

        var sharpe = average / deviation * Math.Sqrt(252d);
        return double.IsFinite(sharpe) ? sharpe : null;
    }

    private static PointInTimeBacktestResult Restricted(string reason) =>
        new(false, 0, null, null, null, null, null, Array.Empty<PointInTimeBacktestTrade>(), "策略回测受限", reason);

    private static bool IsSha256(string value) =>
        value.Length == 64 && value.All(character => character is >= '0' and <= '9' or >= 'a' and <= 'f' or >= 'A' and <= 'F');
}

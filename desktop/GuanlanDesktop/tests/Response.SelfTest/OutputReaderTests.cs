using GuanlanDesktop.Services;

internal static class OutputReaderTests
{
    internal static async Task Run()
    {
        int checks = 0;
        void Check(bool pass) { if (!pass) throw new Exception("bounded_output_reader"); checks++; }
        foreach (int length in new[] { 0, 1, 8191, 8192, 8193, 32768 })
        {
            var text = new string('估', length);
            int exceeded = 0;
            using var reader = new StringReader(text);
            Check(await ChartOutputReader.ReadAsync(reader, length, ()=>exceeded++, default) == text);
            Check(exceeded == 0);
        }
        foreach (int limit in new[] { 0, 1, 8191, 8192, 8193 })
        {
            using var reader = new CountingReader(limit + 1000000);
            int exceeded = 0;
            try { await ChartOutputReader.ReadAsync(reader, limit, ()=>exceeded++, default); throw new Exception("limit_not_enforced"); }
            catch (IOException) { Check(exceeded == 1); Check(reader.ReadCount == limit + 1); }
        }
        using (var cancelled = new CancellationTokenSource())
        {
            cancelled.Cancel();
            using var reader = new CountingReader(100);
            try { await ChartOutputReader.ReadAsync(reader, 100, ()=>{}, cancelled.Token); throw new Exception("cancellation_ignored"); }
            catch (OperationCanceledException) { Check(reader.ReadCount == 0); }
            try { await ChartOutputReader.DrainAsync(reader, cancelled.Token); throw new Exception("drain_cancellation_ignored"); }
            catch (OperationCanceledException) { Check(reader.ReadCount == 0); }
        }
        using (var diagnostics = new CountingReader(1000000))
        {
            await ChartOutputReader.DrainAsync(diagnostics, default);
            Check(diagnostics.ReadCount == 1000000);
            Check(diagnostics.MaximumRequest <= 8192);
        }
        Console.WriteLine($"PASS {checks} bounded process-output checks");
    }

    private sealed class CountingReader(int length) : TextReader
    {
        public int ReadCount { get; private set; }
        public int MaximumRequest { get; private set; }
        public override ValueTask<int> ReadAsync(Memory<char> buffer, CancellationToken cancellation = default)
        {
            cancellation.ThrowIfCancellationRequested();
            MaximumRequest = Math.Max(MaximumRequest, buffer.Length);
            int count = Math.Min(buffer.Length, length - ReadCount);
            buffer.Span[..count].Fill('x');
            ReadCount += count;
            return ValueTask.FromResult(count);
        }
    }
}

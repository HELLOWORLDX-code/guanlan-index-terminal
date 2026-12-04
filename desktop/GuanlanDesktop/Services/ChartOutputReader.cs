using System.Text;

namespace GuanlanDesktop.Services;

internal static class ChartOutputReader
{
    internal static async Task<string> ReadAsync(TextReader reader, int maximumCharacters,
        Action limitExceeded, CancellationToken cancellation)
    {
        ArgumentOutOfRangeException.ThrowIfNegative(maximumCharacters);
        var result = new StringBuilder(Math.Min(maximumCharacters, 8192));
        var buffer = new char[8192];
        while (true)
        {
            cancellation.ThrowIfCancellationRequested();
            // Read at most one character beyond the limit, not an unbounded tail.
            int wanted = (int)Math.Min(buffer.Length, (long)maximumCharacters - result.Length + 1);
            int count = await reader.ReadAsync(buffer.AsMemory(0, wanted), cancellation).ConfigureAwait(false);
            if (count == 0) return result.ToString();
            if (count > maximumCharacters - result.Length)
            {
                limitExceeded();
                throw new IOException("daily_reader_output_limit");
            }
            result.Append(buffer, 0, count);
        }
    }

    internal static async Task DrainAsync(TextReader reader, CancellationToken cancellation)
    {
        // Do not retain or expose arbitrary child-process diagnostics.
        var buffer = new char[8192];
        while (true)
        {
            cancellation.ThrowIfCancellationRequested();
            if (await reader.ReadAsync(buffer.AsMemory(), cancellation).ConfigureAwait(false) == 0) return;
        }
    }
}

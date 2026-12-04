using System.Diagnostics;
using System.Text;
using System.Text.Json;
using GuanlanDesktop.Services;

internal static class RealPipeTests
{
    internal static async Task Run()
    {
        string[] codes = ["000300.CSI","000905.CSI","000016.SH","399006.SZ","000001.SH","399001.SZ","399005.SZ"];
        long totalRows = 0;
        int maximumOutput = 0;
        foreach (string code in codes)
        foreach (string metric in new[]{"pe_source","pe_ttm","pb"})
        {
            var (json, killed) = await Read(code, metric, 32 * 1024 * 1024);
            if (killed || json is null) throw new Exception("normal_output_rejected");
            using var document = JsonDocument.Parse(json);
            var response = document.RootElement;
            var rows = ResearchChartResponse.Read(response, code, metric, "valuation_band", "all", "current", null, null);
            if (rows.Length < 20 || rows.Length != response.GetProperty("items").GetArrayLength())
                throw new Exception("normal_daily_rows_truncated");
            totalRows += rows.Length;
            maximumOutput = Math.Max(maximumOutput, json.Length);
            Console.WriteLine($"PASS real pipe {code} {metric}: {rows.Length} daily rows; {json.Length} characters");
        }
        var overflow = await Read(codes[0], "pb", 1024);
        if (overflow.Json is not null || !overflow.Killed) throw new Exception("overflow_not_stopped");
        Console.WriteLine($"PASS actual oversized child stopped; 21 normal queries, {totalRows} daily rows, maximum {maximumOutput} characters");
    }

    private static async Task<(string? Json, bool Killed)> Read(string code, string metric, int limit)
    {
        var start = new ProcessStartInfo {
            FileName=@"E:\观澜指数估值软件\guanlan\runtime\python\python.exe",
            WorkingDirectory=@"E:\观澜指数估值软件\guanlan", UseShellExecute=false, CreateNoWindow=true,
            RedirectStandardOutput=true, RedirectStandardError=true, StandardOutputEncoding=Encoding.UTF8
        };
        foreach(var key in start.Environment.Keys.ToArray())
            if(new[]{"TOKEN","PROXY","SECRET","PASSWORD"}.Any(s=>key.Contains(s,StringComparison.OrdinalIgnoreCase)))
                start.Environment.Remove(key);
        foreach(var arg in new[]{"-I","-B",@"E:\观澜指数估值软件\guanlan\daily_valuation\cli.py","chart",
            "--code",code,"--period","all","--perspective","current","--metric",metric,"--chart-mode","valuation_band"})
            start.ArgumentList.Add(arg);
        using var process=Process.Start(start) ?? throw new IOException("reader_start_failed");
        using var cancellation = new CancellationTokenSource(TimeSpan.FromSeconds(30));
        bool stopped=false;
        void Stop() {
            stopped=true;
            try { if(!process.HasExited) process.Kill(true); }
            catch(Exception ex) when(ex is InvalidOperationException or System.ComponentModel.Win32Exception) { }
        }
        using var registration=cancellation.Token.Register(Stop);
        var output=ChartOutputReader.ReadAsync(process.StandardOutput,limit,Stop,cancellation.Token);
        var errors=ChartOutputReader.DrainAsync(process.StandardError,cancellation.Token);
        try {
            await Task.WhenAll(process.WaitForExitAsync(cancellation.Token),output,errors);
            if(process.ExitCode!=0) throw new IOException("reader_failed");
            return (await output,stopped);
        }
        catch(IOException) when(stopped && output.IsFaulted && process.HasExited) { return (null,true); }
        finally { if(!process.HasExited) Stop(); }
    }
}

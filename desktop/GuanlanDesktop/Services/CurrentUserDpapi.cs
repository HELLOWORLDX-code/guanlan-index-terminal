using System.Runtime.InteropServices;
using System.Security.Cryptography;

namespace GuanlanDesktop.Services;

/// <summary>Small Windows-only DPAPI boundary shared by local status verification tests.</summary>
internal static class CurrentUserDpapi
{
    private const int CryptProtectUiForbidden = 0x1;

    [StructLayout(LayoutKind.Sequential)]
    private struct DataBlob
    {
        public int ByteCount;
        public IntPtr Data;
    }

    [DllImport("crypt32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern bool CryptProtectData(ref DataBlob input, string? description, IntPtr optionalEntropy, IntPtr reserved, IntPtr prompt, int flags, out DataBlob output);

    [DllImport("crypt32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern bool CryptUnprotectData(ref DataBlob input, IntPtr description, IntPtr optionalEntropy, IntPtr reserved, IntPtr prompt, int flags, out DataBlob output);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern IntPtr LocalFree(IntPtr memory);

    internal static byte[] Protect(byte[] plaintext) => Transform(plaintext, protect: true);
    internal static byte[] Unprotect(byte[] ciphertext) => Transform(ciphertext, protect: false);

    private static byte[] Transform(byte[] input, bool protect)
    {
        ArgumentNullException.ThrowIfNull(input);
        var inputMemory = Marshal.AllocHGlobal(input.Length);
        try
        {
            Marshal.Copy(input, 0, inputMemory, input.Length);
            var source = new DataBlob { ByteCount = input.Length, Data = inputMemory };
            DataBlob output;
            var succeeded = protect
                ? CryptProtectData(ref source, null, IntPtr.Zero, IntPtr.Zero, IntPtr.Zero, CryptProtectUiForbidden, out output)
                : CryptUnprotectData(ref source, IntPtr.Zero, IntPtr.Zero, IntPtr.Zero, IntPtr.Zero, CryptProtectUiForbidden, out output);
            if (!succeeded)
            {
                throw new CryptographicException(Marshal.GetLastWin32Error());
            }
            try
            {
                var bytes = new byte[output.ByteCount];
                Marshal.Copy(output.Data, bytes, 0, bytes.Length);
                return bytes;
            }
            finally
            {
                if (output.Data != IntPtr.Zero) LocalFree(output.Data);
            }
        }
        finally
        {
            Marshal.FreeHGlobal(inputMemory);
        }
    }
}

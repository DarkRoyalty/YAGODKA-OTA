using System.Diagnostics;
using System.Security.Cryptography;
using System.Runtime.InteropServices;
using System.Security.Cryptography.X509Certificates;

namespace Yagodka.Ota.Desktop;

internal static class WindowsAuthenticodeVerifier
{
    private static readonly Guid GenericVerifyV2 = new("00AAC56B-CD44-11d0-8CC2-00C04FC295EE");
    private const uint UiChoiceNone = 2;
    private const uint RevokeWholeChain = 1;
    private const uint ChoiceFile = 1;
    private const uint StateVerify = 1;
    private const uint StateClose = 2;
    private const uint RevocationCheckChainExcludeRoot = 0x00000080;

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct WinTrustFileInfo
    {
        public uint Size;
        public IntPtr FilePath;
        public IntPtr FileHandle;
        public IntPtr KnownSubject;
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct WinTrustData
    {
        public uint Size;
        public IntPtr PolicyCallbackData;
        public IntPtr SipClientData;
        public uint UiChoice;
        public uint RevocationChecks;
        public uint UnionChoice;
        public IntPtr FileInfo;
        public uint StateAction;
        public IntPtr StateData;
        public IntPtr UrlReference;
        public uint ProviderFlags;
        public uint UiContext;
        public IntPtr SignatureSettings;
    }

    [DllImport("wintrust.dll", ExactSpelling = true, PreserveSig = true, SetLastError = false)]
    private static extern int WinVerifyTrust(IntPtr windowHandle, [In] ref Guid actionId, [In] ref WinTrustData trustData);

    public static void Verify(string filePath, string expectedThumbprint, Version expectedVersion, string expectedProductName)
    {
        if (!OperatingSystem.IsWindows())
            throw new PlatformNotSupportedException("Authenticode verification is available only on Windows.");
        var fullPath = Path.GetFullPath(filePath);
        if (!File.Exists(fullPath))
            throw new FileNotFoundException("The downloaded update EXE is missing.", fullPath);

        var pathPointer = Marshal.StringToHGlobalUni(fullPath);
        var fileInfoPointer = IntPtr.Zero;
        var stateHandle = IntPtr.Zero;
        var trustData = new WinTrustData
        {
            Size = (uint)Marshal.SizeOf<WinTrustData>(),
            UiChoice = UiChoiceNone,
            RevocationChecks = RevokeWholeChain,
            UnionChoice = ChoiceFile,
            StateAction = StateVerify,
            ProviderFlags = RevocationCheckChainExcludeRoot
        };
        try
        {
            var fileInfo = new WinTrustFileInfo
            {
                Size = (uint)Marshal.SizeOf<WinTrustFileInfo>(),
                FilePath = pathPointer
            };
            fileInfoPointer = Marshal.AllocHGlobal(Marshal.SizeOf<WinTrustFileInfo>());
            Marshal.StructureToPtr(fileInfo, fileInfoPointer, false);
            trustData.FileInfo = fileInfoPointer;

            var action = GenericVerifyV2;
            var result = WinVerifyTrust(IntPtr.Zero, ref action, ref trustData);
            stateHandle = trustData.StateData;
            if (result != 0)
                throw new System.Security.Cryptography.CryptographicException($"Windows Authenticode trust verification failed (0x{result:X8}).");

            using var certificate = new X509Certificate2(X509Certificate.CreateFromSignedFile(fullPath));
            var actualThumbprint = Normalize(certificate.Thumbprint);
            if (!string.Equals(actualThumbprint, Normalize(expectedThumbprint), StringComparison.Ordinal))
                throw new System.Security.Cryptography.CryptographicException("The downloaded EXE signer does not match the pinned publisher certificate.");

            var now = DateTime.UtcNow;
            if (now < certificate.NotBefore.ToUniversalTime() || now > certificate.NotAfter.ToUniversalTime())
                throw new System.Security.Cryptography.CryptographicException("The downloaded EXE publisher certificate is outside its validity period.");

            var keyUsage = certificate.Extensions.OfType<X509KeyUsageExtension>().FirstOrDefault();
            if (keyUsage is not null && !keyUsage.KeyUsages.HasFlag(X509KeyUsageFlags.DigitalSignature))
                throw new System.Security.Cryptography.CryptographicException("The downloaded EXE certificate does not permit digital signatures.");
            var eku = certificate.Extensions.OfType<X509EnhancedKeyUsageExtension>().FirstOrDefault();
            if (eku is null || !eku.EnhancedKeyUsages.Cast<Oid>().Any(oid => oid.Value == "1.3.6.1.5.5.7.3.3"))
                throw new System.Security.Cryptography.CryptographicException("The downloaded EXE certificate must explicitly allow code signing.");

            var versionInfo = FileVersionInfo.GetVersionInfo(fullPath);
            if (!string.Equals(versionInfo.ProductName, expectedProductName, StringComparison.Ordinal) ||
                !Version.TryParse(versionInfo.FileVersion, out var actualVersion) ||
                actualVersion != expectedVersion)
                throw new InvalidDataException("The downloaded EXE product name or file version does not match its signed manifest.");
        }
        finally
        {
            if (stateHandle != IntPtr.Zero)
            {
                trustData.StateData = stateHandle;
                trustData.StateAction = StateClose;
                var action = GenericVerifyV2;
                _ = WinVerifyTrust(IntPtr.Zero, ref action, ref trustData);
            }
            if (fileInfoPointer != IntPtr.Zero) Marshal.FreeHGlobal(fileInfoPointer);
            Marshal.FreeHGlobal(pathPointer);
        }
    }

    private static string Normalize(string value) =>
        new(value.Where(Uri.IsHexDigit).ToArray()).ToUpperInvariant();
}

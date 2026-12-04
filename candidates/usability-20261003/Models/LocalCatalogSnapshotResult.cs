namespace GuanlanDesktop.Models;

/// <summary>
/// The only result shape consumed by the UI for local catalog snapshots.
/// Diagnostic details, raw input, paths, URLs, and untrusted error text are deliberately excluded.
/// </summary>
public sealed record LocalCatalogSnapshotResult(
    LocalCatalogSnapshotState State,
    string StatusText,
    IReadOnlyList<LocalCatalogEntry> Entries)
{
    public bool IsVerifiedRestrictedCatalog => State == LocalCatalogSnapshotState.VerifiedRestrictedCatalog;
    public bool IsExpired { get; init; }
    public DateTimeOffset? CacheExpiresAt { get; init; }

    public static LocalCatalogSnapshotResult Expired(DateTimeOffset expiresAt) => new(
        LocalCatalogSnapshotState.Restricted,
        "目录身份缓存已过期；须重新核验身份并受控发布。现有数据库未被清空。",
        []) { IsExpired = true, CacheExpiresAt = expiresAt };

    public static LocalCatalogSnapshotResult Unconfigured() => new(
        LocalCatalogSnapshotState.Unconfigured,
        "本地目录校验尚未配置；市场数据与正式估值保持关闭。",
        []);

    public static LocalCatalogSnapshotResult Restricted() => new(
        LocalCatalogSnapshotState.Restricted,
        "本地目录未通过完整性或状态校验；市场数据与正式估值保持关闭。",
        []);

    public static LocalCatalogSnapshotResult Verified(IReadOnlyList<LocalCatalogEntry> entries) => new(
        LocalCatalogSnapshotState.VerifiedRestrictedCatalog,
        "本地目录已验证；仅展示受控目录与受限状态。",
        entries);
}

public enum LocalCatalogSnapshotState
{
    Unconfigured,
    Restricted,
    VerifiedRestrictedCatalog,
}

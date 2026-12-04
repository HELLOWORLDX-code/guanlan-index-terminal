export type IndexIdentityKind = "known-dividend" | "prohibited" | "unknown";

export type IndexIdentity = {
  kind: IndexIdentityKind;
  canonicalCode?: "000922.CSI";
};

export const prohibitedIdentityTestVectors = ["930903", "930903.CSI", "CN.CSI.930903"] as const;

function normalizeIdentity(value: string): string {
  return value.trim().toUpperCase();
}

export function resolveIndexIdentity(value: string): IndexIdentity {
  const normalized = normalizeIdentity(value);
  if (normalized.split(/[.:/_-]+/).includes("930903")) return { kind: "prohibited" };
  if (normalized === "000922" || normalized === "000922.CSI") return { kind: "known-dividend", canonicalCode: "000922.CSI" };
  return { kind: "unknown" };
}

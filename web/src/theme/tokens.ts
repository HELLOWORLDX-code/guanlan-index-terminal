export const guanlanTokens = {
  color: {
    canvas: "#0B0F14", surface: "#151A22", surfaceRaised: "#1A202A", surfaceInset: "#10151C",
    border: "#252C38", borderSubtle: "#1E2530", text: "#F1F3F5", textSecondary: "#8892A0",
    textTertiary: "#657080", info: "#5B9CFF", opportunity: "#49B889", risk: "#D86A73",
    warning: "#C79A46", focus: "#8FB9FF",
  },
  radius: { xs: 2, sm: 4, md: 6, lg: 8 },
  space: { 1: 4, 2: 8, 3: 12, 4: 16, 5: 20, 6: 24, 8: 32 },
  motion: { fast: "160ms", standard: "320ms", page: "360ms", stagger: "60ms" },
} as const;

export const antdTheme = {
  token: {
    colorPrimary: guanlanTokens.color.info, colorInfo: guanlanTokens.color.info,
    colorSuccess: guanlanTokens.color.opportunity, colorError: guanlanTokens.color.risk,
    colorWarning: guanlanTokens.color.warning, colorBgBase: guanlanTokens.color.canvas,
    colorBgContainer: guanlanTokens.color.surface, colorBorder: guanlanTokens.color.border,
    colorText: guanlanTokens.color.text, colorTextSecondary: guanlanTokens.color.textSecondary,
    borderRadius: guanlanTokens.radius.md,
    fontFamily: "'Segoe UI Variable', 'Microsoft YaHei UI', sans-serif",
  },
} as const;

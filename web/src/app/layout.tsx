import type { Metadata } from "next";
import "./globals.css";
export const metadata: Metadata = { title: "观澜指数估值终端", description: "专业指数估值研究终端" };
export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) { return <html lang="zh-CN"><body>{children}</body></html>; }

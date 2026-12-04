"use client";

import { BarChartOutlined, DatabaseOutlined, FileTextOutlined, LineChartOutlined, SearchOutlined, SlidersOutlined } from "@ant-design/icons";
import { Button, ConfigProvider, Input, Modal, Table, Tooltip } from "antd";
import type { InputRef } from "antd";
import type { ColumnsType } from "antd/es/table";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { flushSync } from "react-dom";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { resolveIndexIdentity, type IndexIdentity } from "@/lib/indexIdentity";
import { formalMetricUnavailable, researchStateLabel, restrictedReason, type ResearchState } from "@/lib/researchStates";
import { antdTheme } from "@/theme/tokens";

type NavItem = { href: string; label: string; key: string; icon: ReactNode };
const navigation: NavItem[] = [
  { href: "/dashboard", label: "Dashboard", key: "d", icon: <BarChartOutlined /> },
  { href: "/valuation", label: "Valuation", key: "v", icon: <LineChartOutlined /> },
  { href: "/indices/000922.CSI", label: "Index Research", key: "i", icon: <SearchOutlined /> },
  { href: "/strategy", label: "Strategy", key: "s", icon: <SlidersOutlined /> },
  { href: "/backtest", label: "Backtest", key: "b", icon: <LineChartOutlined /> },
  { href: "/data", label: "Data Center", key: "c", icon: <DatabaseOutlined /> },
  { href: "/reports", label: "Reports", key: "r", icon: <FileTextOutlined /> },
];
const primaryIndices = [
  { key: "000300.CSI", name: "沪深300", status: "monitoring" as ResearchState }, { key: "000905.CSI", name: "中证500", status: "monitoring" as ResearchState },
  { key: "399006.SZ", name: "创业板指", status: "restricted" as ResearchState }, { key: "SPX.USA", name: "标普500", status: "restricted" as ResearchState }, { key: "NDX.USA", name: "纳斯达克100", status: "restricted" as ResearchState },
];
function RestrictedCell() { return <Tooltip title="正式估值未开放"><span className="restricted-cell">{formalMetricUnavailable()}</span></Tooltip>; }
function ResearchStateMark({ state }: { state: ResearchState }) { return <span className={`state-mark state-mark--${state}`}>{researchStateLabel(state)}</span>; }
const tableColumns: ColumnsType<(typeof primaryIndices)[number]> = [
  { title: "指数", dataIndex: "name", key: "name", render: (value, record) => <Link href={`/indices/${record.key}`}>{value}</Link> },
  { title: "点位", key: "close", align: "right", render: () => <RestrictedCell /> }, { title: "PE", key: "pe", align: "right", render: () => <RestrictedCell /> },
  { title: "PB", key: "pb", align: "right", render: () => <RestrictedCell /> }, { title: "股息率", key: "dividend", align: "right", render: () => <RestrictedCell /> },
  { title: "历史分位（Historical Percentile）", key: "percentile", align: "right", render: () => <RestrictedCell /> },
  { title: "研究状态", dataIndex: "status", key: "status", render: (status: ResearchState) => <ResearchStateMark state={status} /> },
  { title: "趋势", key: "trend", align: "right", render: () => <span className="muted-dash" aria-label="趋势数据受限">—</span> },
];
function RestrictedPanel({ title, children }: { title: string; children: ReactNode }) { return <section className="research-panel" aria-label={title}><div className="panel-heading"><h2>{title}</h2><span className="status-line">{researchStateLabel("restricted")}</span></div>{children}</section>; }
function DashboardContent() { return <div className="research-stack"><section className="market-focus" aria-labelledby="market-intelligence-heading"><div><p className="eyebrow">Market Intelligence Center</p><h1 id="market-intelligence-heading">市场整体估值与研究状态</h1></div><div className="market-status" aria-label="市场综合估值位置受限"><span>市场综合估值位置</span><strong>—</strong><small>正式估值尚未开放</small></div></section><RestrictedPanel title="主要指数研究表"><p className="panel-caption">监测目录已建立；数值、分位和结论须等待同口径来源、许可与模型门禁。</p><Table className="research-table" columns={tableColumns} dataSource={primaryIndices} pagination={false} size="middle" rowKey="key" /></RestrictedPanel><div className="research-grid research-grid--lower"><RestrictedPanel title="Valuation Map"><div className="restricted-empty"><strong>二维估值地图尚未开放</strong><span>估值水平与盈利质量须在同一观察日期、同一正式模型下同时可用。</span></div></RestrictedPanel><RestrictedPanel title="AI Research Summary"><div className="restricted-empty"><strong>以下仅解释监测数据，不构成正式估值结论。</strong><span>当前没有可引用的正式指标、历史样本或研究结论。</span></div></RestrictedPanel></div></div>; }
const pageContent: Record<string, { eyebrow: string; title: string; description: string; next: string }> = {
  "/valuation": { eyebrow: "Valuation", title: "估值比较研究", description: "仅同口径、已正式开放的指数才会进入可比研究表。", next: "等待正式模型、历史覆盖与数据日期门禁。" },
  "/strategy": { eyebrow: "Strategy", title: "策略研究定义", description: "研究规则可以被定义，但不代表策略已经运行或有效。", next: "等待 PIT 数据、版本化交易规则与样本边界。" },
  "/backtest": { eyebrow: "Strategy Backtest", title: "回测结果", description: "历史收益、胜率、回撤和夏普仅来自已版本化且可复现的回测运行。", next: "历史与模型门禁未满足。" },
  "/data": { eyebrow: "Data Center", title: "数据覆盖与更新批次", description: "这里将展示可审计的数据日期、来源层级、覆盖范围与重试状态。", next: "真实日更与来源回执尚未投入使用。" },
  "/reports": { eyebrow: "Reports", title: "研究报告目录", description: "报告必须关联数据快照、模型版本和生成日期。", next: "尚无可引用的正式研究报告。" },
};
function IndexContent({ identity }: { identity: IndexIdentity }) { const prohibited = identity.kind === "prohibited"; const known = identity.kind === "known-dividend"; return <div className="research-stack"><section className="market-focus" aria-labelledby="index-heading"><div><p className="eyebrow">Index Research</p><h1 id="index-heading">{known ? "中证红利" : prohibited ? "指数身份受限" : "指数身份待核验"}</h1><p className="identity-line">{known ? "000922.CSI · 红利价值 · PR 变体待核验" : prohibited ? "禁配标识 · 不提供别名映射或研究上下文" : "未验证的 canonical identity"}</p></div><ResearchStateMark state={prohibited ? "exception" : "restricted"} /></section><RestrictedPanel title="数据与身份"><div className="restricted-empty"><strong>{prohibited ? "该标识不可作为中证红利的别名或替代" : "正式估值未开放"}</strong><span>{prohibited ? "身份已禁配；请使用经过目录验证的 canonical code。" : restrictedReason}</span></div></RestrictedPanel><div className="research-grid research-grid--lower"><RestrictedPanel title="核心指标"><p className="panel-caption">PE、PB、股息率、盈利收益率与风险溢价均需独立定义、日期、单位、变体和回执。</p><p className="panel-caption">可购买产品：产品证据待核验，暂不显示最低成本或购买建议。</p></RestrictedPanel><RestrictedPanel title="研究分解"><p className="panel-caption">模型待验证。任何 Valuation / Growth / Risk / Momentum 分量缺失时不输出综合分。</p></RestrictedPanel></div></div>; }
function GenericContent({ pathname }: { pathname: string }) { const content = pageContent[pathname] ?? pageContent["/dashboard"]; return <div className="research-stack"><section className="market-focus" aria-labelledby="section-heading"><div><p className="eyebrow">{content.eyebrow}</p><h1 id="section-heading">{content.title}</h1><p className="section-description">{content.description}</p></div></section><RestrictedPanel title="受限研究状态"><div className="restricted-empty"><strong>{researchStateLabel("restricted")}</strong><span>{content.next}</span></div></RestrictedPanel></div>; }
function SearchDialog({ open, onClose, returnFocus, inputRef }: { open: boolean; onClose: () => void; returnFocus: () => void; inputRef: React.RefObject<InputRef | null> }) { const router = useRouter(); const [query, setQuery] = useState(""); const prohibitedQuery = resolveIndexIdentity(query).kind === "prohibited"; useEffect(() => { if (open) inputRef.current?.focus({ preventScroll: true }); }, [inputRef, open]); const results = prohibitedQuery ? [] : [{ group: "指数", label: "中证红利", meta: "000922.CSI · 监测中", href: "/indices/000922.CSI" }, { group: "成分股", label: "成分股研究", meta: "受限 · 目录待接入", href: "/data" }, { group: "行业", label: "行业指数", meta: "监测候选", href: "/valuation" }, { group: "指标", label: "历史分位", meta: "正式口径待开放", href: "/valuation" }, { group: "页面命令", label: "数据中心", meta: "查看来源与批次状态", href: "/data" }].filter((item) => !query || `${item.label}${item.meta}`.toLowerCase().includes(query.toLowerCase())); return <Modal open={open} forceRender title="全局研究搜索" footer={null} centered width={640} onCancel={() => { onClose(); returnFocus(); }} afterClose={returnFocus} className="command-modal"><Input ref={inputRef} value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索指数、股票、行业、指标或页面命令" prefix={<SearchOutlined />} aria-label="全局研究搜索" /><div className="command-results" aria-live="polite">{results.map((item) => <button key={`${item.group}-${item.label}`} type="button" className="command-result" onClick={() => { router.push(item.href); onClose(); returnFocus(); }}><span className="command-group">{item.group}</span><span>{item.label}</span><small>{item.meta}</small></button>)}{results.length === 0 && <p className="command-empty">{prohibitedQuery ? "该身份已禁配，不能映射为中证红利或进入研究助手。" : "未找到可验证身份的结果；不会跳转到正式估值。"}</p>}</div></Modal>; }
export function TerminalShell() {
  const pathname = usePathname();
  const router = useRouter();
  const [searchOpen, setSearchOpen] = useState(false);
  const [assistantOpen, setAssistantOpen] = useState(false);
  const searchOpenRef = useRef(false);
  const searchButtonRef = useRef<HTMLButtonElement>(null);
  const searchInputRef = useRef<InputRef>(null);
  const compactAssistantToggleRef = useRef<HTMLButtonElement>(null);
  const desktopAssistantToggleRef = useRef<HTMLButtonElement>(null);
  const assistantHeadingRef = useRef<HTMLHeadingElement>(null);
  const focusAssistantAfterOpenRef = useRef(false);
  const returnAssistantFocusAfterCloseRef = useRef(false);
  const mainId = useId();

  const focusAssistantToggle = () => {
    const toggle = window.matchMedia("(max-width: 1180px)").matches ? compactAssistantToggleRef.current : desktopAssistantToggleRef.current;
    toggle?.focus();
  };
  const toggleAssistant = () => {
    setAssistantOpen((current) => {
      const next = !current;
      focusAssistantAfterOpenRef.current = next;
      returnAssistantFocusAfterCloseRef.current = !next;
      return next;
    });
  };
  const closeAssistant = () => {
    focusAssistantAfterOpenRef.current = false;
    returnAssistantFocusAfterCloseRef.current = true;
    setAssistantOpen(false);
  };
  const openSearch = () => {
    flushSync(() => {
      searchOpenRef.current = true;
      setSearchOpen(true);
    });
    searchInputRef.current?.focus({ preventScroll: true });
  };
  const closeSearch = () => {
    flushSync(() => {
      searchOpenRef.current = false;
      setSearchOpen(false);
    });
    searchButtonRef.current?.focus({ preventScroll: true });
  };

  useEffect(() => {
    const compactViewport = window.matchMedia("(max-width: 1060px)");
    const syncAssistantForViewport = () => {
      focusAssistantAfterOpenRef.current = false;
      returnAssistantFocusAfterCloseRef.current = false;
      setAssistantOpen(!compactViewport.matches);
    };
    syncAssistantForViewport();
    compactViewport.addEventListener("change", syncAssistantForViewport);
    return () => compactViewport.removeEventListener("change", syncAssistantForViewport);
  }, []);

  useEffect(() => {
    if (assistantOpen && focusAssistantAfterOpenRef.current) {
      focusAssistantAfterOpenRef.current = false;
      window.requestAnimationFrame(() => {
        assistantHeadingRef.current?.focus({ preventScroll: true });
        assistantHeadingRef.current?.scrollIntoView({ block: "nearest", behavior: "auto" });
      });
    }
    if (!assistantOpen && returnAssistantFocusAfterCloseRef.current) {
      returnAssistantFocusAfterCloseRef.current = false;
      window.requestAnimationFrame(focusAssistantToggle);
    }
  }, [assistantOpen]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const active = event.target as HTMLElement | null;
      const editing = active?.tagName === "INPUT" || active?.tagName === "TEXTAREA" || active?.isContentEditable;
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") { event.preventDefault(); openSearch(); return; }
      if ((event.ctrlKey || event.metaKey) && event.key === ".") { event.preventDefault(); toggleAssistant(); return; }
      if (event.key === "Escape" && searchOpenRef.current) { closeSearch(); return; }
      if (editing) return;
      if (event.key.toLowerCase() === "g" && !event.ctrlKey && !event.metaKey) {
        const next = (nextEvent: KeyboardEvent) => {
          const target = navigation.find((item) => item.key === nextEvent.key.toLowerCase());
          if (target) { nextEvent.preventDefault(); router.push(target.href); }
          window.removeEventListener("keydown", next);
        };
        window.addEventListener("keydown", next, { once: true });
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [router, searchOpen]);

  const activeIdentity = pathname.startsWith("/indices/") ? resolveIndexIdentity(decodeURIComponent(pathname.split("/").pop() ?? "")) : undefined;
  const content = pathname === "/dashboard" ? <DashboardContent /> : activeIdentity ? <IndexContent identity={activeIdentity} /> : <GenericContent pathname={pathname} />;
  return <ConfigProvider theme={antdTheme}><a className="skip-link" href={`#${mainId}`}>跳到主研究区</a><div className={`terminal-shell ${assistantOpen ? "assistant-visible" : "assistant-collapsed"}`}><aside className="side-navigation" aria-label="主导航"><Link className="brand" href="/dashboard" aria-label="观澜指数估值终端，返回工作台"><span className="brand-mark" aria-hidden="true">观</span><span><b>观澜</b><small>指数估值终端</small></span></Link><nav><p className="nav-caption">研究工作区</p><ul>{navigation.map((item) => <li key={item.href}><Link href={item.href} aria-current={pathname === item.href || (item.href.startsWith("/indices") && pathname.startsWith("/indices")) ? "page" : undefined}><span aria-hidden="true">{item.icon}</span><span>{item.label}</span><kbd>G {item.key.toUpperCase()}</kbd></Link></li>)}</ul></nav><div className="nav-footer"><span className="state-mark state-mark--monitoring">本地研究候选</span><p>不构成投资建议</p></div></aside><div className="workspace"><header className="command-bar"><div className="breadcrumb"><span>研究工作区</span><span aria-hidden="true">/</span><strong>{navigation.find((item) => pathname === item.href || (item.href.startsWith("/indices") && pathname.startsWith("/indices")))?.label ?? "Dashboard"}</strong></div><Button ref={searchButtonRef} className="search-trigger" onClick={openSearch} aria-haspopup="dialog"><SearchOutlined /> 搜索指数、股票、行业或指标 <kbd>Ctrl + K</kbd></Button><Button ref={compactAssistantToggleRef} type="text" className="assistant-toggle" onClick={toggleAssistant} aria-expanded={assistantOpen} aria-controls="ai-research-assistant">AI 助手 <kbd>Ctrl + .</kbd></Button><div className="data-context"><span className="context-dot" aria-hidden="true" /> <span>数据状态：监测候选</span><Button ref={desktopAssistantToggleRef} type="text" onClick={toggleAssistant} aria-expanded={assistantOpen} aria-controls="ai-research-assistant">AI 助手 <kbd>Ctrl + .</kbd></Button></div></header><main id={mainId} className="main-research" tabIndex={-1}>{content}</main></div>{assistantOpen && <aside id="ai-research-assistant" className="ai-assistant" aria-label="AI 研究助手"><div className="assistant-heading"><div><p className="eyebrow">AI Research Assistant</p><h2 ref={assistantHeadingRef} tabIndex={-1}>研究辅助</h2></div><Button type="text" onClick={closeAssistant} aria-label="收起 AI 研究助手">收起</Button></div><div className="assistant-notice"><strong>以下仅解释监测数据，不构成正式估值结论。</strong><p>助手只可引用已在当前页面展示的许可字段；没有正式数据时不会生成评分、历史阶段、概率、目标价或买卖指令。</p></div><div className="assistant-section"><span>当前可用范围</span><p>无可引用的正式指标</p></div><div className="assistant-section"><span>数据边界</span><p>来源、许可、历史和模型门禁尚未完成。</p></div><p className="assistant-disclaimer">非投资建议 · 本地受控研究工作区</p></aside>}</div><SearchDialog open={searchOpen} onClose={closeSearch} returnFocus={() => searchButtonRef.current?.focus({ preventScroll: true })} inputRef={searchInputRef} /></ConfigProvider>;
}

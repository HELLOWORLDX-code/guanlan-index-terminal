export type ResearchState = "monitoring" | "delayed" | "restricted" | "exception";
const stateLabel: Record<ResearchState, string> = { monitoring: "监测中", delayed: "数据延迟", restricted: "正式估值未开放", exception: "来源待核验" };
export function researchStateLabel(state: ResearchState): string { return stateLabel[state]; }
export function formalMetricUnavailable(): string { return "—"; }
export const restrictedReason = "首批指数仍在完成来源、许可、历史与模型门禁。";

/**
 * Design tokens for the OmniRAG UI.
 *
 * Every colour and size used by the React components lives in this file.
 * Tailwind scans this file through `content: ["./src/**\/*.{ts,tsx}"]`, so
 * literal utility strings here are included in the final CSS.
 */

export const colors = {
  mist: "#F2F5F3",
  ink: "#162327",
  slate: "#58696F",
  rule: "#D2DCD9",
  teal: "#0C665D",
  alert: "#B3261E",
  white: "#FFFFFF",
  node: {
    Concept: "#2F6690",
    Entity: "#7A5AA6",
    Decision: "#A66A1F",
    Source: "#5B6B73",
    Question: "#A34E6B",
  },
} as const;

export type NodeType = keyof typeof colors.node;

/** Convert a token hex colour into rgba for canvas drawing. */
export function withAlpha(hex: string, alpha: number): string {
  const clean = hex.replace("#", "");
  const red = Number.parseInt(clean.slice(0, 2), 16);
  const green = Number.parseInt(clean.slice(2, 4), 16);
  const blue = Number.parseInt(clean.slice(4, 6), 16);
  return `rgba(${red}, ${green}, ${blue}, ${alpha})`;
}

const focus =
  "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0C665D]";
const quietTransition = "transition-colors motion-reduce:transition-none";

export const typography = {
  display: "font-['Newsreader']",
  ui: "font-['IBM_Plex_Sans']",
  meta: "font-['IBM_Plex_Sans'] text-[12px] leading-[16px]",
  body: "font-['IBM_Plex_Sans'] text-[14px] leading-[20px]",
  lead: "font-['IBM_Plex_Sans'] text-[16px] leading-[24px]",
  section: "font-['IBM_Plex_Sans'] text-[20px] leading-[28px] font-medium",
  subheading: "font-['IBM_Plex_Sans'] text-[16px] leading-[24px] font-semibold",
  title:
    "font-['Newsreader'] text-[26px] leading-[32px] font-medium sm:text-[28px] sm:leading-[34px]",
  prompt:
    "font-['Newsreader'] text-[28px] leading-[34px] font-medium sm:text-[36px] sm:leading-[40px]",
  answer:
    "font-['Newsreader'] text-[18px] leading-[28px] sm:text-[20px] sm:leading-[30px]",
  tabular: "tabular-nums",
} as const;

export const dot = {
  Concept: "bg-[#2F6690]",
  Entity: "bg-[#7A5AA6]",
  Decision: "bg-[#A66A1F]",
  Source: "bg-[#5B6B73]",
  Question: "bg-[#A34E6B]",
  Neutral: "bg-[#58696F]",
} as const;

export const common = {
  srOnly: "sr-only",
  panel: "border border-[#D2DCD9] bg-[#FFFFFF]",
  rule: "border-[#D2DCD9]",
  focus,
  error:
    "border-l-4 border-[#B3261E] bg-[#FFFFFF] px-4 py-3 font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#B3261E]",
  notice:
    "border-l-4 border-[#0C665D] bg-[#FFFFFF] px-4 py-3 font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#162327]",
  noticeNeutral:
    "border-l-4 border-[#58696F] bg-[#FFFFFF] px-4 py-3 font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#162327]",
  buttonPrimary: `inline-flex min-h-[44px] items-center justify-center rounded-[2px] bg-[#0C665D] px-4 py-2 font-['IBM_Plex_Sans'] text-[14px] leading-[20px] font-medium text-[#FFFFFF] ${quietTransition} hover:bg-[#162327] disabled:cursor-not-allowed disabled:opacity-50 ${focus}`,
  buttonSecondary: `inline-flex min-h-[44px] items-center justify-center rounded-[2px] border border-[#D2DCD9] bg-[#FFFFFF] px-4 py-2 font-['IBM_Plex_Sans'] text-[14px] leading-[20px] font-medium text-[#162327] ${quietTransition} hover:border-[#162327] disabled:cursor-not-allowed disabled:opacity-50 ${focus}`,
  buttonQuiet: `rounded-[2px] font-['IBM_Plex_Sans'] text-[12px] leading-[16px] text-[#0C665D] underline underline-offset-2 ${quietTransition} hover:text-[#162327] ${focus}`,
  input: `w-full rounded-[2px] border border-[#D2DCD9] bg-[#FFFFFF] px-3 py-2 font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#162327] placeholder:text-[#58696F] ${focus}`,
  inputHeight: "min-h-[44px]",
  tagRow: "flex flex-wrap items-center gap-[6px]",
  tagText:
    "font-['IBM_Plex_Sans'] text-[12px] leading-[16px] text-[#162327]",
  tagDot: "inline-block h-[8px] w-[8px] shrink-0 rounded-full",
  loading:
    "font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#58696F]",
  empty:
    "font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#58696F]",
} as const;

export const shell = {
  page: "h-[100dvh] overflow-hidden bg-[#F2F5F3] font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#162327]",
  frame: "flex h-full min-h-0",
  sidebar:
    "hidden w-[216px] shrink-0 flex-col border-r border-[#D2DCD9] bg-[#FFFFFF] px-5 py-5 lg:flex",
  brand:
    "font-['Newsreader'] text-[22px] leading-[28px] font-semibold tracking-[-0.01em] text-[#162327]",
  sidebarNav: "mt-8 flex flex-col gap-[2px]",
  navItem: `flex w-full items-center rounded-[2px] px-3 py-2 text-left text-[14px] leading-[20px] ${quietTransition} ${focus}`,
  navItemActive: "bg-[#F2F5F3] font-medium text-[#0C665D]",
  navItemIdle: "text-[#58696F] hover:bg-[#F2F5F3] hover:text-[#162327]",
  main: "flex min-w-0 flex-1 flex-col",
  topbar:
    "flex min-h-[60px] shrink-0 items-center justify-between gap-3 border-b border-[#D2DCD9] bg-[#FFFFFF] px-4 py-3 sm:px-6",
  topbarLeft: "flex min-w-0 items-center gap-3",
  topbarPage:
    "hidden font-['IBM_Plex_Sans'] text-[14px] leading-[20px] font-medium text-[#162327] lg:inline",
  mobileBrand:
    "font-['Newsreader'] text-[20px] leading-[26px] font-semibold text-[#162327] lg:hidden",
  topbarRight: "flex min-w-0 items-center gap-2 sm:gap-3",
  user: "max-w-[130px] truncate text-[12px] leading-[16px] text-[#58696F] sm:max-w-[280px] sm:text-[14px] sm:leading-[20px]",
  userPrefix: "hidden sm:inline",
  signOutButton:
    "inline-flex min-h-[36px] items-center justify-center rounded-[2px] border border-[#D2DCD9] bg-[#FFFFFF] px-3 py-1.5 font-['IBM_Plex_Sans'] text-[12px] leading-[16px] font-medium text-[#162327] transition-colors motion-reduce:transition-none hover:border-[#162327] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0C665D]",
  mobileNav:
    "flex shrink-0 gap-1 overflow-x-auto border-b border-[#D2DCD9] bg-[#FFFFFF] px-3 py-2 lg:hidden",
  mobileNavItem: `shrink-0 rounded-[2px] px-3 py-1.5 text-[14px] leading-[20px] ${quietTransition} ${focus}`,
  mobileNavItemActive: "bg-[#F2F5F3] font-medium text-[#0C665D]",
  mobileNavItemIdle: "text-[#58696F] hover:bg-[#F2F5F3] hover:text-[#162327]",
  contentScroll: "min-h-0 flex-1 overflow-y-auto",
  contentFill: "min-h-0 flex-1 overflow-hidden",
  signedOutPage:
    "flex min-h-[100dvh] items-center justify-center bg-[#F2F5F3] px-4 font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#162327]",
  signedOutPanel:
    "w-full max-w-[440px] border-y border-[#D2DCD9] bg-[#FFFFFF] px-6 py-8 sm:px-8",
  signedOutBrand:
    "font-['Newsreader'] text-[24px] leading-[30px] font-semibold text-[#162327]",
  signedOutTitle:
    "mt-6 font-['Newsreader'] text-[26px] leading-[32px] font-medium sm:text-[28px] sm:leading-[34px]",
  signedOutText: "mt-2 text-[16px] leading-[24px] text-[#58696F]",
  signedOutAction: "mt-6",
  signedOutError: "mt-4 border-l-4 border-[#B3261E] bg-[#FFFFFF] px-4 py-3 text-[14px] leading-[20px] text-[#B3261E]",
} as const;

export const ask = {
  page: "mx-auto w-full max-w-[1200px] px-4 py-6 sm:px-6 sm:py-8 lg:px-8",
  header: "flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between",
  title:
    "max-w-[18ch] font-['Newsreader'] text-[28px] leading-[34px] font-medium text-[#162327] sm:text-[36px] sm:leading-[40px]",
  uploadButton:
    "inline-flex min-h-[40px] items-center justify-center self-start rounded-[2px] border border-[#D2DCD9] bg-[#FFFFFF] px-3 py-2 font-['IBM_Plex_Sans'] text-[12px] leading-[16px] font-medium text-[#162327] transition-colors motion-reduce:transition-none hover:border-[#162327] disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0C665D]",
  form: "mt-6 flex flex-col gap-2 sm:flex-row",
  input: `min-h-[44px] flex-1 rounded-[2px] border border-[#D2DCD9] bg-[#FFFFFF] px-3 py-2 font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#162327] placeholder:text-[#58696F] ${focus}`,
  askButton:
    "inline-flex min-h-[44px] shrink-0 items-center justify-center rounded-[2px] bg-[#0C665D] px-4 py-2 font-['IBM_Plex_Sans'] text-[14px] leading-[20px] font-medium text-[#FFFFFF] transition-colors motion-reduce:transition-none hover:bg-[#162327] disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0C665D]",
  stopButton:
    "inline-flex min-h-[44px] shrink-0 items-center justify-center rounded-[2px] border border-[#D2DCD9] bg-[#FFFFFF] px-4 py-2 font-['IBM_Plex_Sans'] text-[14px] leading-[20px] font-medium text-[#162327] transition-colors motion-reduce:transition-none hover:border-[#162327] disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0C665D]",
  uploadStatus:
    "mt-3 border-l-4 bg-[#FFFFFF] px-4 py-3 font-['IBM_Plex_Sans'] text-[14px] leading-[20px]",
  uploadStatusNeutral: "border-[#D2DCD9] text-[#162327]",
  uploadStatusOk: "border-[#0C665D] text-[#162327]",
  uploadStatusError: "border-[#B3261E] text-[#B3261E]",
  uploadFileName: "break-all font-medium",
  uploadLine: "mt-1 text-[14px] leading-[20px]",
  uploadError: "mt-1 text-[12px] leading-[16px] text-[#B3261E]",
  uploadHint: "text-[12px] leading-[16px] text-[#58696F]",
  error: "mt-4 border-l-4 border-[#B3261E] bg-[#FFFFFF] px-4 py-3 font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#B3261E]",
  layout:
    "mt-8 grid gap-6 md:grid-cols-[minmax(0,1fr)_280px] lg:grid-cols-[minmax(0,1fr)_360px] lg:gap-8",
  answerColumn: "min-w-0",
  answerPanel:
    "min-h-[300px] border-y border-[#D2DCD9] bg-[#FFFFFF] px-5 py-5 sm:px-6 sm:py-6",
  panelLabel:
    "font-['IBM_Plex_Sans'] text-[12px] leading-[16px] font-medium text-[#58696F]",
  answerText:
    "mt-3 max-w-[68ch] whitespace-pre-wrap font-['Newsreader'] text-[18px] leading-[28px] text-[#162327] sm:text-[20px] sm:leading-[30px]",
  answerEmpty:
    "mt-3 max-w-[68ch] font-['Newsreader'] text-[20px] leading-[28px] text-[#58696F]",
  streamStatus:
    "mt-3 font-['IBM_Plex_Sans'] text-[12px] leading-[16px] text-[#58696F]",
  confidence:
    "min-h-[188px] border-b border-[#D2DCD9] bg-[#FFFFFF] px-5 py-5 sm:px-6",
  confidenceTitle:
    "font-['IBM_Plex_Sans'] text-[16px] leading-[24px] font-semibold text-[#162327]",
  confidenceLevel:
    "mt-2 font-['IBM_Plex_Sans'] text-[14px] leading-[20px] font-medium text-[#162327]",
  confidenceSentence:
    "mt-1 max-w-[68ch] font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#58696F]",
  confidenceList:
    "mt-3 space-y-1 font-['IBM_Plex_Sans'] text-[12px] leading-[16px] text-[#58696F]",
  confidencePlaceholder:
    "mt-2 max-w-[68ch] font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#58696F]",
  evidenceRail:
    "min-w-0 border-t border-[#D2DCD9] pt-5 md:border-l md:border-t-0 md:pl-6 md:pt-0 lg:pl-8",
  evidenceHeader: "flex items-baseline justify-between gap-2",
  evidenceTitle:
    "font-['IBM_Plex_Sans'] text-[20px] leading-[28px] font-medium text-[#162327]",
  evidenceCount:
    "font-['IBM_Plex_Sans'] text-[12px] leading-[16px] tabular-nums text-[#58696F]",
  evidenceEmpty:
    "mt-3 min-h-[240px] font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#58696F]",
  evidenceList: "mt-4 space-y-5",
  evidenceItem: "min-w-0",
  evidenceTop: "flex flex-wrap items-center gap-2",
  evidenceType:
    "font-['IBM_Plex_Sans'] text-[12px] leading-[16px] font-medium text-[#162327]",
  evidenceLink:
    "rounded-[2px] font-['IBM_Plex_Sans'] text-[12px] leading-[16px] text-[#0C665D] underline underline-offset-2 transition-colors motion-reduce:transition-none hover:text-[#162327] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0C665D]",
  evidenceMeta:
    "mt-1 font-['IBM_Plex_Sans'] text-[12px] leading-[16px] text-[#58696F]",
  evidenceExcerpt:
    "mt-2 font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#162327]",
  evidenceNotice:
    "mt-4 border-l-4 border-[#58696F] bg-[#FFFFFF] px-3 py-2 font-['IBM_Plex_Sans'] text-[12px] leading-[16px] text-[#58696F]",
} as const;

export const graph = {
  minWidth: 320,
  minHeight: 300,
  labelSize: 11,
  labelMaxChars: 34,
  labelFont: '"IBM Plex Sans", sans-serif',
  page: "flex h-full min-h-0 flex-col bg-[#FFFFFF]",
  toolbar:
    "flex shrink-0 flex-wrap items-center gap-3 border-b border-[#D2DCD9] bg-[#FFFFFF] px-4 py-3 sm:px-6",
  searchWrap: "min-w-[180px] flex-1 sm:max-w-[280px]",
  searchInput:
    "h-[40px] w-full rounded-[2px] border border-[#D2DCD9] bg-[#FFFFFF] px-3 font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#162327] placeholder:text-[#58696F] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0C665D]",
  legend: "flex flex-wrap items-center gap-x-4 gap-y-2",
  legendItem:
    "inline-flex items-center gap-[6px] font-['IBM_Plex_Sans'] text-[12px] leading-[16px] text-[#162327]",
  legendDot: "inline-block h-[10px] w-[10px] shrink-0 rounded-full",
  error:
    "flex flex-wrap items-center justify-between gap-3 border-b border-[#B3261E] bg-[#FFFFFF] px-4 py-3 font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#B3261E] sm:px-6",
  retryButton:
    "inline-flex min-h-[36px] items-center justify-center rounded-[2px] border border-[#B3261E] bg-[#FFFFFF] px-3 py-1.5 font-['IBM_Plex_Sans'] text-[12px] leading-[16px] font-medium text-[#B3261E] transition-colors motion-reduce:transition-none hover:bg-[#F2F5F3] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0C665D]",
  canvasArea: "relative min-h-0 flex-1",
  canvasHost: "absolute inset-0",
  loadingOverlay:
    "absolute left-1/2 top-4 z-10 -translate-x-1/2 border border-[#D2DCD9] bg-[#FFFFFF] px-3 py-1.5 font-['IBM_Plex_Sans'] text-[12px] leading-[16px] text-[#58696F]",
  emptyOverlay:
    "absolute inset-0 z-10 flex flex-col items-center justify-center gap-3 px-6 text-center font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#58696F]",
  emptyAction:
    "inline-flex min-h-[40px] items-center justify-center rounded-[2px] border border-[#D2DCD9] bg-[#FFFFFF] px-3 py-2 font-['IBM_Plex_Sans'] text-[12px] leading-[16px] font-medium text-[#162327] transition-colors motion-reduce:transition-none hover:border-[#162327] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0C665D]",
  detailPanel:
    "absolute inset-x-0 bottom-0 z-20 max-h-[62%] overflow-y-auto border-t border-[#D2DCD9] bg-[#FFFFFF] px-4 py-4 sm:inset-y-0 sm:left-auto sm:right-0 sm:max-h-none sm:w-[340px] sm:border-l sm:border-t-0 sm:px-5 sm:py-5",
  detailHeader: "flex items-start justify-between gap-3",
  detailHeaderText: "min-w-0",
  detailTypeRow: "flex items-center gap-[6px]",
  detailType:
    "font-['IBM_Plex_Sans'] text-[12px] leading-[16px] text-[#58696F]",
  detailTitle:
    "mt-1 font-['Newsreader'] text-[22px] leading-[28px] font-medium text-[#162327]",
  detailClose:
    "shrink-0 rounded-[2px] font-['IBM_Plex_Sans'] text-[12px] leading-[16px] text-[#0C665D] underline underline-offset-2 transition-colors motion-reduce:transition-none hover:text-[#162327] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0C665D]",
  detailSection: "mt-5 border-t border-[#D2DCD9] pt-4",
  detailSectionTitle:
    "font-['IBM_Plex_Sans'] text-[12px] leading-[16px] font-medium text-[#58696F]",
  detailList:
    "mt-2 space-y-1 font-['IBM_Plex_Sans'] text-[12px] leading-[16px]",
  detailRow: "flex gap-2",
  detailKey: "shrink-0 text-[#58696F]",
  detailValue: "min-w-0 break-words text-[#162327]",
  detailRelationship: "break-words text-[#162327]",
  detailSource: "break-all text-[#162327]",
  detailMuted: "text-[#58696F]",
  detailStats:
    "mt-4 flex gap-4 font-['IBM_Plex_Sans'] text-[12px] leading-[16px] tabular-nums text-[#58696F]",
  detailLoading:
    "min-h-[180px] font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#58696F]",
  scrubber:
    "flex shrink-0 flex-col gap-2 border-t border-[#D2DCD9] bg-[#FFFFFF] px-4 py-3 sm:flex-row sm:items-center sm:gap-4 sm:px-6",
  scrubberLabel:
    "font-['IBM_Plex_Sans'] text-[12px] leading-[16px] text-[#58696F]",
  scrubberInput: "h-[20px] w-full accent-[#0C665D] sm:flex-1",
  scrubberMeta:
    "flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1 font-['IBM_Plex_Sans'] text-[12px] leading-[16px] tabular-nums text-[#58696F]",
  scrubberDate: "font-medium text-[#162327]",
} as const;

export const team = {
  page: "mx-auto w-full max-w-[1200px] px-4 py-6 sm:px-6 sm:py-8 lg:px-8",
  header: "flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between",
  title:
    "font-['Newsreader'] text-[26px] leading-[32px] font-medium text-[#162327] sm:text-[28px] sm:leading-[34px]",
  summaryWrap: "mt-3 min-h-[56px] max-w-[68ch]",
  summary:
    "font-['Newsreader'] text-[18px] leading-[28px] text-[#162327]",
  summaryLoading:
    "font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#58696F]",
  refreshButton:
    "inline-flex min-h-[40px] shrink-0 items-center justify-center rounded-[2px] border border-[#D2DCD9] bg-[#FFFFFF] px-3 py-2 font-['IBM_Plex_Sans'] text-[12px] leading-[16px] font-medium text-[#162327] transition-colors motion-reduce:transition-none hover:border-[#162327] disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0C665D]",
  metrics:
    "mt-6 grid grid-cols-2 gap-px border-y border-[#D2DCD9] bg-[#D2DCD9] sm:grid-cols-4",
  metric: "bg-[#FFFFFF] px-4 py-3",
  metricLabel:
    "font-['IBM_Plex_Sans'] text-[12px] leading-[16px] text-[#58696F]",
  metricValue:
    "mt-1 font-['IBM_Plex_Sans'] text-[20px] leading-[28px] font-medium tabular-nums text-[#162327]",
  error: "mt-4 border-l-4 border-[#B3261E] bg-[#FFFFFF] px-4 py-3 font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#B3261E]",
  notice:
    "mt-4 border-l-4 border-[#58696F] bg-[#FFFFFF] px-4 py-3 font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#162327]",
  grid: "mt-8 grid gap-8 lg:grid-cols-[minmax(0,1.15fr)_minmax(0,0.85fr)] lg:gap-10",
  section: "min-w-0",
  sectionHeader:
    "flex items-baseline justify-between gap-3 border-b border-[#D2DCD9] pb-2",
  sectionTitle:
    "font-['IBM_Plex_Sans'] text-[20px] leading-[28px] font-medium text-[#162327]",
  sectionCount:
    "font-['IBM_Plex_Sans'] text-[12px] leading-[16px] tabular-nums text-[#58696F]",
  sectionNote:
    "mt-3 max-w-[68ch] font-['IBM_Plex_Sans'] text-[12px] leading-[16px] text-[#58696F]",
  peopleList: "mt-4 divide-y divide-[#D2DCD9] border-b border-[#D2DCD9]",
  personRow: "py-4",
  personName:
    "font-['IBM_Plex_Sans'] text-[14px] leading-[20px] font-semibold text-[#162327]",
  personItems: "mt-2 space-y-1",
  personItem:
    "flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 font-['IBM_Plex_Sans'] text-[14px] leading-[20px]",
  personConcept: "text-[#162327]",
  personScore:
    "font-['IBM_Plex_Sans'] text-[12px] leading-[16px] tabular-nums text-[#58696F]",
  gapList: "mt-4 space-y-3",
  gapItem: "border-l-2 border-[#A34E6B] bg-[#FFFFFF] px-4 py-3",
  gapText:
    "font-['IBM_Plex_Sans'] text-[14px] leading-[20px] font-medium text-[#162327]",
  gapMeta:
    "mt-1 font-['IBM_Plex_Sans'] text-[12px] leading-[16px] text-[#58696F]",
  placeholder:
    "mt-4 min-h-[180px] border-y border-[#D2DCD9] bg-[#FFFFFF] px-4 py-5 font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#58696F]",
  emptyAction: "mt-3",
  emptyButton:
    "inline-flex min-h-[40px] items-center justify-center rounded-[2px] border border-[#D2DCD9] bg-[#FFFFFF] px-3 py-2 font-['IBM_Plex_Sans'] text-[12px] leading-[16px] font-medium text-[#162327] transition-colors motion-reduce:transition-none hover:border-[#162327] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0C665D]",
} as const;

export const review = {
  page: team.page,
  header: team.header,
  title: team.title,
  intro:
    "mt-2 max-w-[68ch] font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#58696F]",
  refreshButton: team.refreshButton,
  error: team.error,
  notice: common.notice,
  section: team.section,
  sectionHeader: team.sectionHeader,
  sectionTitle: team.sectionTitle,
  sectionCount: team.sectionCount,
  list: team.peopleList,
  row: "flex flex-col gap-3 py-4 sm:flex-row sm:items-start sm:justify-between",
  rowText: "min-w-0",
  pairName:
    "font-['IBM_Plex_Sans'] text-[14px] leading-[20px] font-semibold text-[#162327]",
  pairMeta:
    "mt-1 font-['IBM_Plex_Sans'] text-[12px] leading-[16px] tabular-nums text-[#58696F]",
  actions: "flex shrink-0 flex-wrap items-center gap-2",
  mergeButton: common.buttonPrimary,
  rejectButton: common.buttonSecondary,
  undoButton: common.buttonSecondary,
  placeholder: team.placeholder,
} as const;

export const documents = {
  page: "mx-auto w-full max-w-[1200px] px-4 py-6 sm:px-6 sm:py-8 lg:px-8",
  header: "flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between",
  title:
    "font-['Newsreader'] text-[26px] leading-[32px] font-medium text-[#162327] sm:text-[28px] sm:leading-[34px]",
  intro:
    "mt-2 max-w-[68ch] font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#58696F]",
  refreshButton:
    "inline-flex min-h-[40px] shrink-0 items-center justify-center rounded-[2px] border border-[#D2DCD9] bg-[#FFFFFF] px-3 py-2 font-['IBM_Plex_Sans'] text-[12px] leading-[16px] font-medium text-[#162327] transition-colors motion-reduce:transition-none hover:border-[#162327] disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0C665D]",
  error: "mt-4 border-l-4 border-[#B3261E] bg-[#FFFFFF] px-4 py-3 font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#B3261E]",
  notice:
    "mt-4 border-l-4 border-[#0C665D] bg-[#FFFFFF] px-4 py-3 font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#162327]",
  ledger: "mt-6 border-y border-[#D2DCD9] bg-[#FFFFFF]",
  head:
    "hidden grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)_120px_120px] gap-4 border-b border-[#D2DCD9] px-4 py-3 font-['IBM_Plex_Sans'] text-[12px] leading-[16px] font-medium text-[#58696F] md:grid",
  row:
    "flex flex-col gap-3 border-b border-[#D2DCD9] px-4 py-4 last:border-b-0 md:grid md:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)_120px_120px] md:items-center md:gap-4",
  docCell: "min-w-0",
  tagRow: "flex flex-wrap items-center gap-2",
  typeLabel:
    "font-['IBM_Plex_Sans'] text-[14px] leading-[20px] font-medium text-[#162327]",
  docMeta:
    "mt-1 font-['IBM_Plex_Sans'] text-[12px] leading-[16px] text-[#58696F]",
  personCell: "min-w-0",
  cellLabel:
    "mb-1 block font-['IBM_Plex_Sans'] text-[12px] leading-[16px] text-[#58696F] md:hidden",
  personLabel:
    "font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#162327]",
  personMissing:
    "font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#58696F]",
  approvalsCell:
    "font-['IBM_Plex_Sans'] text-[14px] leading-[20px] tabular-nums text-[#162327]",
  actionCell: "flex items-center md:justify-start",
  approvedText:
    "font-['IBM_Plex_Sans'] text-[14px] leading-[20px] font-medium text-[#0C665D]",
  readButton:
    "inline-flex min-h-[36px] items-center justify-center rounded-[2px] border border-[#D2DCD9] bg-[#FFFFFF] px-3 py-1.5 font-['IBM_Plex_Sans'] text-[12px] leading-[16px] font-medium text-[#162327] transition-colors motion-reduce:transition-none hover:border-[#162327] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0C665D]",
  detail:
    "mt-6 border-y border-[#D2DCD9] bg-[#FFFFFF] px-4 py-5 sm:px-6",
  detailHeader:
    "flex flex-col gap-3 border-b border-[#D2DCD9] pb-4 sm:flex-row sm:items-start sm:justify-between",
  detailTitle:
    "font-['Newsreader'] text-[22px] leading-[28px] text-[#162327]",
  detailMeta:
    "mt-1 font-['IBM_Plex_Sans'] text-[12px] leading-[16px] text-[#58696F]",
  detailContent:
    "mt-4 whitespace-pre-wrap font-['IBM_Plex_Sans'] text-[14px] leading-[22px] text-[#162327]",
  detailSubheading:
    "mt-6 font-['IBM_Plex_Sans'] text-[14px] leading-[20px] font-semibold text-[#162327]",
  approvalList:
    "mt-2 space-y-1 font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#162327]",
  approvalMeta:
    "font-['IBM_Plex_Sans'] text-[12px] leading-[16px] text-[#58696F]",
  detailActions: "mt-6 flex flex-wrap items-center gap-3",
  approveButton:
    "inline-flex min-h-[36px] items-center justify-center rounded-[2px] border border-[#D2DCD9] bg-[#FFFFFF] px-3 py-1.5 font-['IBM_Plex_Sans'] text-[12px] leading-[16px] font-medium text-[#162327] transition-colors motion-reduce:transition-none hover:border-[#162327] disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0C665D]",
  placeholder:
    "flex min-h-[220px] flex-col items-center justify-center border-y border-[#D2DCD9] bg-[#FFFFFF] px-4 py-8 text-center font-['IBM_Plex_Sans'] text-[14px] leading-[20px] text-[#58696F]",
  emptyAction: "mt-3",
  emptyButton:
    "inline-flex min-h-[40px] items-center justify-center rounded-[2px] border border-[#D2DCD9] bg-[#FFFFFF] px-3 py-2 font-['IBM_Plex_Sans'] text-[12px] leading-[16px] font-medium text-[#162327] transition-colors motion-reduce:transition-none hover:border-[#162327] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#0C665D]",
} as const;

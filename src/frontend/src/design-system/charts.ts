export type ThemeMode = "dark" | "light";

export interface ChartPalette {
  primary: string;
  secondary: string;
  success: string;
  warning: string;
  critical: string;
  grid: string;
  axisText: string;
  tooltipBg: string;
  tooltipBorder: string;
  tooltipText: string;
}

export const APMS_CHART_PALETTE: Record<ThemeMode, ChartPalette> = {
  dark: {
    primary: "#426B8A",
    secondary: "#3978A8",
    success: "#23845B",
    warning: "#B7791F",
    critical: "#C44747",
    grid: "#495057",
    axisText: "#adb5bd",
    tooltipBg: "#212529",
    tooltipBorder: "#6c757d",
    tooltipText: "#f8f9fa",
  },
  light: {
    primary: "#426B8A",
    secondary: "#3978A8",
    success: "#23845B",
    warning: "#B7791F",
    critical: "#C44747",
    grid: "#dee2e6",
    axisText: "#6c757d",
    tooltipBg: "#ffffff",
    tooltipBorder: "#ced4da",
    tooltipText: "#212529",
  },
};

import type { SVGProps } from "react";

type IconProps = SVGProps<SVGSVGElement>;

export function IconOverview(props: IconProps) {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" {...props}>
      <rect x="2" y="2" width="5" height="5" rx="1" />
      <rect x="9" y="2" width="5" height="5" rx="1" />
      <rect x="2" y="9" width="5" height="5" rx="1" />
      <rect x="9" y="9" width="5" height="5" rx="1" />
    </svg>
  );
}

export function IconClients(props: IconProps) {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" {...props}>
      <rect x="2" y="3" width="12" height="10" rx="1.2" />
      <line x1="2" y1="6.5" x2="14" y2="6.5" />
      <line x1="6.5" y1="6.5" x2="6.5" y2="13" />
    </svg>
  );
}

export function IconDeliberations(props: IconProps) {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" {...props}>
      <circle cx="3.5" cy="4" r="1.5" />
      <circle cx="12.5" cy="4" r="1.5" />
      <circle cx="8" cy="12" r="1.5" />
      <line x1="5" y1="4" x2="11" y2="4" />
      <line x1="4.4" y1="5.2" x2="7.2" y2="10.7" />
      <line x1="11.6" y1="5.2" x2="8.8" y2="10.7" />
    </svg>
  );
}

export function IconGovernance(props: IconProps) {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" {...props}>
      <path d="M8 1.8L13.5 4v3.8c0 3.2-2.2 5.4-5.5 6.4C4.7 13.2 2.5 11 2.5 7.8V4L8 1.8z" />
      <polyline points="5.5 8 7.3 9.7 10.7 6.2" />
    </svg>
  );
}

export function IconEvaluation(props: IconProps) {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" {...props}>
      <line x1="2.5" y1="13.5" x2="13.5" y2="13.5" />
      <rect x="3.5" y="8" width="2.2" height="5.5" />
      <rect x="7" y="4.5" width="2.2" height="9" />
      <rect x="10.5" y="2.5" width="2.2" height="11" />
    </svg>
  );
}

export function IconMenu(props: IconProps) {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" {...props}>
      <line x1="2.5" y1="4.5" x2="13.5" y2="4.5" />
      <line x1="2.5" y1="8" x2="13.5" y2="8" />
      <line x1="2.5" y1="11.5" x2="13.5" y2="11.5" />
    </svg>
  );
}

export function IconSun(props: IconProps) {
  return (
    <svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" {...props}>
      <circle cx="8" cy="8" r="3" />
      <line x1="8" y1="1.5" x2="8" y2="3" />
      <line x1="8" y1="13" x2="8" y2="14.5" />
      <line x1="1.5" y1="8" x2="3" y2="8" />
      <line x1="13" y1="8" x2="14.5" y2="8" />
      <line x1="3.4" y1="3.4" x2="4.5" y2="4.5" />
      <line x1="11.5" y1="11.5" x2="12.6" y2="12.6" />
      <line x1="12.6" y1="3.4" x2="11.5" y2="4.5" />
      <line x1="4.5" y1="11.5" x2="3.4" y2="12.6" />
    </svg>
  );
}

export function IconMoon(props: IconProps) {
  return (
    <svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" {...props}>
      <path d="M12.8 10.2A5.5 5.5 0 0 1 5.8 3.2 5.5 5.5 0 1 0 12.8 10.2z" />
    </svg>
  );
}

export function IconLock(props: IconProps) {
  return (
    <svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" {...props}>
      <rect x="3" y="7" width="10" height="7" rx="1.2" />
      <path d="M5.5 7V5a2.5 2.5 0 0 1 5 0v2" />
    </svg>
  );
}

export function IconPlay(props: IconProps) {
  return (
    <svg width="13" height="13" viewBox="0 0 16 16" fill="currentColor" {...props}>
      <polygon points="4,2.8 13,8 4,13.2" />
    </svg>
  );
}

export function IconCheckCircle(props: IconProps) {
  return (
    <svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.75" {...props}>
      <circle cx="8" cy="8" r="6" />
      <polyline points="5.2 8.2 7.2 10.1 10.9 6.1" />
    </svg>
  );
}

export function IconAlertTriangle(props: IconProps) {
  return (
    <svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.75" {...props}>
      <polygon points="8,2.2 14,13.2 2,13.2" />
      <line x1="8" y1="6.2" x2="8" y2="9.4" />
      <line x1="8" y1="11.3" x2="8.01" y2="11.3" />
    </svg>
  );
}

export function IconXCircle(props: IconProps) {
  return (
    <svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.75" {...props}>
      <circle cx="8" cy="8" r="6" />
      <line x1="5.7" y1="5.7" x2="10.3" y2="10.3" />
      <line x1="10.3" y1="5.7" x2="5.7" y2="10.3" />
    </svg>
  );
}

export function IconInfoCircle(props: IconProps) {
  return (
    <svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.75" {...props}>
      <circle cx="8" cy="8" r="6" />
      <line x1="8" y1="7.2" x2="8" y2="11" />
      <line x1="8" y1="5" x2="8.01" y2="5" />
    </svg>
  );
}

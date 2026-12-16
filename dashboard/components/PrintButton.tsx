"use client";
import { IconPrint } from "./Icons";
export default function PrintButton({ label = "Print or save as PDF" }: { label?: string }) {
  return <button type="button" className="btn noprint" onClick={() => window.print()}><IconPrint width={16} height={16} />{label}</button>;
}

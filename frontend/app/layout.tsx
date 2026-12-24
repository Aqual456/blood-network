import "@fontsource-variable/inter";
import "leaflet/dist/leaflet.css";
import "./globals.css";
import type { Metadata } from "next";
import World from "@/components/cells";
import { Follower } from "@/components/play";

export const metadata: Metadata = { title: "Blood Network", description: "Emergency blood matching and reservation" };
export default function Root({ children }: { children: React.ReactNode }) {
  return <html lang="en"><body><World /><Follower />{children}</body></html>;
}

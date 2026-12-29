import type { Metadata } from "next";

import { AppShell } from "@/components/app-shell";
import { pageLocale } from "@/lib/page";

export const metadata: Metadata = { robots: { index: false } };

/** Layout of the signed-in area: reads the language, wraps the pages in the app shell and keeps them out of search engines. */
export default async function AppLayout({ children, params }: LayoutProps<"/[lang]/app">) {
  const { lang, t } = await pageLocale(params);
  return <AppShell lang={lang} t={t}>{children}</AppShell>;
}

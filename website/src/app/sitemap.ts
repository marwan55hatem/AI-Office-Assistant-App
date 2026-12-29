import type { MetadataRoute } from "next";

/** The public address of the site, used in robots.txt and the sitemap. */
const SITE = process.env.SITE_URL ?? "http://localhost:3100";
/** The public pages, in every language. */
const PATHS = ["", "/how-it-works", "/features", "/privacy", "/download", "/faq", "/signup"];

/** sitemap.xml: lists each public page once, with its English and Arabic addresses as alternatives. */
export default function sitemap(): MetadataRoute.Sitemap {
  return PATHS.map((path) => ({
    url: `${SITE}/en${path}`,
    alternates: { languages: { en: `${SITE}/en${path}`, ar: `${SITE}/ar${path}` } },
  }));
}

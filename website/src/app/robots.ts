import type { MetadataRoute } from "next";

/** The public address of the site, used in robots.txt and the sitemap. */
const SITE = process.env.SITE_URL ?? "http://localhost:3100";

/** robots.txt: search engines may read the public pages but not the signed-in area or the API. */
export default function robots(): MetadataRoute.Robots {
  return {
    rules: { userAgent: "*", allow: "/", disallow: ["/api/", "/en/app", "/ar/app"] },
    sitemap: `${SITE}/sitemap.xml`,
  };
}

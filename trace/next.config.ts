import type { NextConfig } from "next";

// Built once into plain files, and served by the back office (server/backoffice.py), so there is no Node at run time.
// `npm run dev` is for working on the page itself: it runs on port 3001 and asks the back office on 3000.
const working = process.env.NODE_ENV === "development";
const config: NextConfig = {
  devIndicators: false,
  ...(working
    ? { rewrites: async () => [{ source: "/api/:path*", destination: "http://127.0.0.1:3000/api/:path*" }] }
    : { output: "export", trailingSlash: true }), // trailingSlash: /login/ is login/index.html, which the back office serves
};
export default config;

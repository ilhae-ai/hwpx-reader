import { defineConfig, defineWorker } from "cf/config";

// hwpx.ilhae.ai 소개 페이지·설치 스크립트·스킬 zip (정적 파일만 있는 Worker)
// 파일 만들기: python3 tools/build_site.py   →   배포: cf deploy _site
export default defineConfig({
  worker: defineWorker({
    name: "hwpx",
    compatibilityDate: "2026-12-01",
    domains: ["hwpx.ilhae.ai"],
    assets: {
      htmlHandling: "auto-trailing-slash",
      notFoundHandling: "404-page",
    },
  }),
});

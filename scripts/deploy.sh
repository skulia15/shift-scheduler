#!/usr/bin/env bash
# Builds the UI into backend/web and deploys backend/ to Vercel (production).
# First time: `cd backend && vercel link`, then `vercel env add APP_PASSWORD production`.
set -euo pipefail
cd "$(dirname "$0")/.."
(cd frontend && pnpm build)
rm -rf backend/web && cp -R frontend/dist backend/web
cd backend && vercel deploy --prod "$@"

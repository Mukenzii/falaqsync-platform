# FalaqSync React UI

React 19, shadcn/ui Radix/Nova, Tailwind 4, Vite and Recharts. Uses the Falaq navy/cobalt/sky palette. All assets and fonts are self-hosted; the UI does not depend on a CDN at runtime.

## Build

From the project root:

```sh
npm --prefix frontend ci
npm --prefix frontend run build
```

This typechecks the TypeScript components, builds the React bundle, writes public/platform.js and public/platform.css, and generates the HTML entries with content-hashed asset URLs. The existing Python server serves the result. Node is only needed to build, not on the production app server.

## Edit

- src/main.jsx: shell, template adapter, React catalog and reporting renderers.
- src/index.css: semantic brand tokens, layouts and dynamic result styles.
- src/components/ui: actual CLI-installed Shadcn components.
- pages/*.html: source templates containing the existing field IDs and controller list. Never edit generated public/*.html directly.
- ../public/*.js: marketplace business controllers, loaded sequentially after React mounts.

The adapter preserves native form names, default values, constraints, events, dialog methods and controller IDs. Empty results containers belong to the controllers. Catalog and chart rendering uses explicit React entry points; no DOM mutation observer replaces controls. API requests and publish/stock confirmation remain in the existing controllers. Login serves the same bundle through public asset routes; protected API routes remain protected.

## Validate

```sh
node --test test_catalog_ui.cjs test_sales_data.cjs test_wb_visibility.cjs
```

Run Python regression tests with isolated data and external networking disabled. Check desktop and mobile catalog selection/pagination, daily/weekly/monthly/custom report periods, per-book analytics, form defaults and mobile drawer. Visual tests use synthetic data; never publish or change marketplace stock to test a layout.

Deployment must include the compiled assets, generated HTML, changed controllers and server.py as one release. Keep a checksum-guarded backup before replacing files. The Python process must restart when server.py changes.

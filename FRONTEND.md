# FlezPay React frontend

The new frontend is isolated from the Django project in `apps/`. It contains three independently buildable Vite applications that currently use local mock data:

- `apps/website` — public marketing site (port 5173)
- `apps/merchant` — merchant Business OS (port 5174)
- `apps/vendor` — wholesale vendor portal (port 5175)

Shared visual tokens and application-shell styles live in `packages/ui/`. No Python files or Django templates are part of this frontend workspace.

## Run locally

Install JavaScript dependencies from the repository root with `npm install`, then start one app:

```sh
npm run dev:website
npm run dev:merchant
npm run dev:vendor
```

Build the three applications with `npm run build`.

## Current scope

The apps are frontend prototypes. Their sample orders, products, sales figures, notifications, and interactions are mock data; no Django endpoints are called and no financial or procurement action is real. The marketing routes share a feature landing-page layout. Merchant routes currently include dashboard, insights, POS, orders, customers, inventory, wholesale marketplace, online store, and settings. Vendor routes currently include dashboard, products, merchant orders, settlements, and vendor profile.

Before production use, replace mock data with endpoint contracts confirmed against the Django API, then add authentication, permissions, real forms, and deployment routing for the three hostnames.

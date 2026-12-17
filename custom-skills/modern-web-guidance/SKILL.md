---
name: Modern Web Guidance
domain: ui_ux_design
description: Modern HTML, CSS, DOM, Popover, Dialog, Container Queries, View Transitions, CWV, and accessibility best practices.
---

# Modern Web Platform Guidance Skill

## Core Principles & Native APIs First
1. **Prefer Native Browser Primitives over Heavy JS Libraries**:
   - Use `<dialog>` with `showModal()` for accessible modal dialogs.
   - Use the native Popover API (`popover`, `invokertarget`) for tooltips, dropdowns, and menus.
   - Use CSS Container Queries (`@container`) for component-driven responsive design.
   - Use CSS Anchor Positioning (`position-try`, `anchor()`) for overlay alignment without JS positioning libraries.
   - Use View Transitions API (`document.startViewTransition()`) for smooth page and element state morphing.
   - Use Scroll-Driven Animations (`animation-timeline: scroll()`) for high-performance scroll effects.
   - Use `content-visibility: auto` to skip rendering offscreen content and optimize rendering performance.
   - Use enhanced native HTML form elements like modernized `<select>` styling.

## Performance & Core Web Vitals (CWV)
- Optimize LCP (Largest Contentful Paint) via `fetchpriority="high"`, preload hints, and efficient image sizing.
- Protect INP (Interaction to Next Paint) by keeping main thread task execution lean and using `requestIdleCallback`.
- Prevent CLS (Cumulative Layout Shift) by setting explicit dimensions on images/iframes and reserving space for dynamic content.
- Ensure strict semantic HTML, robust keyboard navigation, full ARIA attributes where native elements fall short, and dark mode support via `color-scheme` and CSS custom properties.

## Client Security
- Always sanitize untrusted HTML input before rendering; avoid raw `innerHTML` injections.
- Enforce strict Content Security Policy (CSP).
- Leverage modern authentication standards like Passkeys / WebAuthn.

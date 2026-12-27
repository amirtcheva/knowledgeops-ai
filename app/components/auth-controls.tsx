"use client";

import { useEffect, useState } from "react";

type Principal = {
  tenant_id: string;
  subject: string;
  role: "admin" | "operator" | "reviewer" | "viewer";
  auth_method: "oidc" | "api_key" | "development";
};

const API_BASE = (process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000").replace(/\/$/, "");
const API_KEY = process.env.NEXT_PUBLIC_API_KEY || "";

export default function AuthControls() {
  const [principal, setPrincipal] = useState<Principal | null>(null);
  const [checked, setChecked] = useState(false);

  useEffect(() => {
    let cancelled = false;
    const headers = new Headers();
    if (API_KEY) headers.set("X-API-Key", API_KEY);
    fetch(`${API_BASE}/auth/me`, {
      headers,
      credentials: "include",
      cache: "no-store",
    })
      .then(async (response) => {
        if (!response.ok) return null;
        return await response.json() as Principal;
      })
      .then((identity) => {
        if (!cancelled) setPrincipal(identity);
      })
      .catch(() => {
        if (!cancelled) setPrincipal(null);
      })
      .finally(() => {
        if (!cancelled) setChecked(true);
      });
    return () => { cancelled = true; };
  }, []);

  if (!checked) return <span className="h-8 w-20 animate-pulse rounded-lg bg-[#f1f4f1]" />;

  if (!principal) {
    return (
      <a
        href={`${API_BASE}/auth/login`}
        className="inline-flex items-center rounded-lg bg-[#205b43] px-3 py-2 text-xs font-semibold text-white transition hover:bg-[#174a36]"
      >
        Sign in with SSO
      </a>
    );
  }

  if (principal.auth_method === "oidc") {
    return (
      <div className="flex items-center gap-2">
        <span className="hidden text-[10px] text-[#718076] sm:inline">{principal.subject} · {principal.role}</span>
        <a
          href={`${API_BASE}/auth/logout`}
          className="rounded-lg border border-[#e3e9e3] px-3 py-2 text-xs font-semibold text-[#526157] hover:bg-[#f7faf7]"
        >
          Sign out
        </a>
      </div>
    );
  }

  return (
    <span className="hidden rounded-lg bg-[#f1f4f1] px-3 py-2 text-[10px] font-semibold text-[#526157] sm:inline">
      {principal.subject} · {principal.role}
    </span>
  );
}

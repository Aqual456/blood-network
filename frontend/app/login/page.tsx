"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent } from "react";
import { home, Stage } from "@/components/shell";
import { Button, Field, field, Notice, useAction } from "@/components/ui";
import { login } from "@/lib/api";

export default function Login() {
  const router = useRouter(), a = useAction();
  const submit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    const u = await a.run(() => login(String(f.get("email")), String(f.get("password"))));
    if (u) router.replace(home(u));
  };
  return (
    <Stage title={"Sign\nin"}>
      <form onSubmit={submit} className="space-y-6">
        <Field label="Email"><input name="email" type="email" required autoComplete="username" className={field} /></Field>
        <Field label="Password"><input name="password" type="password" required autoComplete="current-password" className={field} /></Field>
        {a.error && <Notice tone={a.code === "account_pending" ? "warn" : "alarm"}>{a.error}</Notice>}
        <Button tone="primary" className="min-h-14 w-full text-lg" disabled={a.busy}>{a.busy ? "Signing in…" : "Sign in"}</Button>
        <p className="text-dim">New hospital or blood bank? <Link href="/signup" className="swipe font-bold text-fg">Create an account</Link></p>
      </form>
    </Stage>
  );
}

import type { Metadata } from "next";
import { ResetForm } from "@/features/account/reset-form";
export const metadata: Metadata = { title: "Choose a new password — Roamora AI", robots: { index: false } };
export default function ResetPasswordPage() { return <ResetForm />; }

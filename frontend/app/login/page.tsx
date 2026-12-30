import { AuthForm } from "@/features/account/auth-form";
export default async function LoginPage({ searchParams }: PageProps<"/login">) {
  return <AuthForm linkUsed={(await searchParams).link === "used"} />;
}

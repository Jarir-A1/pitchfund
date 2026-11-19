import { redirect } from "next/navigation";

export default async function Page({ params }: { params: Promise<{ cid: string }> }) {
  const { cid } = await params;
  redirect(`/investor/c/${cid}/browse`);
}

import Link from "next/link";

export default function NotFound() {
  return (
    <div className="py-20 text-center">
      <p className="text-lg font-semibold">Page not found</p>
      <Link href="/" className="mt-2 inline-block text-sm text-primary underline">Go to dashboard</Link>
    </div>
  );
}

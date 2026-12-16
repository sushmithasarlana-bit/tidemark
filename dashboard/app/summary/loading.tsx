import { SkeletonCard, Skel } from "@/components/Skeleton";
export default function Loading() {
  return (
    <main className="sheet" role="status" aria-label="Loading">
      <Skel h={34} w="30%" /><Skel h={96} w="62%" r={14} /><Skel h={22} w="80%" />
      <div className="cols-2"><SkeletonCard rows={3} /><SkeletonCard rows={3} /></div>
      <SkeletonCard chart />
    </main>
  );
}

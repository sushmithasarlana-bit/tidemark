import { SkeletonCard, Skel } from "@/components/Skeleton";
export default function Loading() {
  return (
    <main className="sheet" role="status" aria-label="Loading">
      <Skel h={30} w="26%" /><Skel h={52} w="60%" r={12} />
      <div className="cols-2"><SkeletonCard rows={3} /><SkeletonCard rows={3} /></div>
      <SkeletonCard chart /><SkeletonCard rows={5} />
    </main>
  );
}

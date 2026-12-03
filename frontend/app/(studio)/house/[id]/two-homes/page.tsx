import TwoHomes from '@/components/TwoHomes';

export default function TwoHomesPage({ params }: { params: { id: string } }) {
  return <TwoHomes houseId={params.id} />;
}

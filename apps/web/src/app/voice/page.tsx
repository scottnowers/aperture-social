import { headers } from 'next/headers';
import { Voice } from '@/components/Voice';
import type { VoiceGuide } from '@/lib/api';
import { load } from '@/lib/backend';

export default async function Page() {
  const voice = await load<VoiceGuide>('/api/voice', await headers());
  return <Voice initial={voice || { text: '', updated_at: null, updated_by: null }} />;
}

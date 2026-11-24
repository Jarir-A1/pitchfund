import type { components } from '../api-types';

type S = components['schemas'];

export type LecturerList = S['LecturerListOut'];
export type Lecturer = S['LecturerOut'];
export type SystemStatus = S['SystemStatusOut'];
export type Profile = S['ProfileOut'];
export type Demographics = S['DemographicsOut'];
export type DataNotice = S['NoticeOut'];
export type MyWallet = S['MyWallet'];

export const accountKeys = {
  lecturers: (status: string, q: string) => ['admin-lecturers', status, q] as const,
  lecturersAll: ['admin-lecturers'] as const,
  system: ['admin-system'] as const,
  profile: ['profile'] as const,
  demographics: ['demographics'] as const,
  notice: (cid: string) => ['notice', cid] as const,
};

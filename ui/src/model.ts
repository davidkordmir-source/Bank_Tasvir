export type Bounds = [number, number, number, number];
export type Measurement = {
  geometric:number; valid:number; samples:number; bands:number[];
  mask:boolean; nodata:boolean; alpha:boolean; measured:number;
};
export type District = {key:string; id:number; path:string; count:number};
export type Photo = {
  measurement?:Measurement & {project:string};
  id: number;
  root_id: number;
  path: string;
  name: string;
  size: number;
  seen: number | null;
  mtime: number | null;
  date: string;
  acquired?: string | null;
  sensor?: string | null;
  reviewed?: boolean;
  copies?: number;
  date_source: 'tiff'|'mtime'|null;
  coverage?: number|null;
  has_outline?: boolean;
  width: number;
  height: number;
  bands: number;
  dtype: string;
  crs: string;
  resolution: number | null;
  lon: number | null;
  lat: number | null;
  west: number;
  east: number;
  south: number;
  north: number;
  region: string;
  country: string;
  iso: string;
  error: string | null;
  manual: number | null;
  mappable: boolean;
  hidden: 0|1;
  sample: number | null;
  favorite: number;
  cloud_pct?: number|null;
  cloud_source?: string|null;
  geo_state?: string;
  nearby?: string|null;
  distance_m?: number|null;
};
export function cloudLabel(photo: Photo) {
  if (photo.cloud_pct == null) return photo.cloud_source ? 'ابر نامشخص' : 'ابر بررسی نشده';
  const source = photo.cloud_source === 'RGB' ? 'برآورد RGB با اطمینان کم' :
    photo.cloud_source === 'QA_PIXEL' ? 'نمونهٔ QA_PIXEL' : photo.cloud_source;
  return 'ابر ' + num(+photo.cloud_pct.toFixed(2)) + '٪ · ' + source;
};
export type Group = {
  count: number;
  id: number;
  lon: number;
  lat: number;
  min_lon: number;
  max_lon: number;
  min_lat: number;
  max_lat: number;
  name: string;
  sample: number | null;
};
export type Results = { count: number; pages: number; page: number; items: Photo[] };
export type Region = { country: string; iso: string; region: string; count: number;
  w: number; s: number; e: number; n: number };
export type Country = { name: string; iso: string; count: number; regions: Region[] };
export type Counts = {
  threshold:number;
  cloudy:number;
  estimated:number;
  failed:number;
  unknown:number;
  total: number;
  favorites: number;
  missing: number;
};
export type Summary = Counts & {
  hidden:number;
  districts:District[];
  size: number;
  roots: {enabled:number; id: number; path: string; count: number; last_scan: string | null}[];
  regions: Region[];
};
export type Scan = {
  phase: 'idle' | 'running' | 'done' | 'cancelled' | 'failed';
  revision: number;
  offline: string[];
  checking?:number[];
  windows: boolean;
  folder: string;
  scanned: number;
  errors: number;
  skipped: number;
  removed: number;
  warning: string;
  started: number;
};
export type Filters = {
  view: keyof typeof views;
  country: string;
  region: string;
  q: string;
  bbox: string;
  from: string;
  to: string;
  bands: string;
  root_id: string;
};
export const initial: Filters = {
  view: 'all', country: '', region: '', q: '', bbox: '', from: '', to: '', bands: '', root_id: '',
};
export const views = {all: 'همه تصاویر', favorites: 'علاقه‌مندی‌ها', missing: 'بدون مختصات',
  cloudy: 'ابری · دادهٔ فایل', estimated: 'احتمال ابر · RGB', unknown: 'ابر نامشخص', failed: 'خطای خواندن', hidden: 'پنهان‌شده‌ها'};
export const sorts = {best: 'بهترین تصویر برای محدوده', recent: 'جدیدترین', oldest: 'قدیمی‌ترین', name: 'نام تصویر', size: 'بیشترین حجم'};

export async function api<T>(url: string, body?: object, signal?: AbortSignal): Promise<T> {
  const response = await fetch('/api/' + url, {
    signal,
    ...(body && {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-Bank-Tasvir': '1'},
      body: JSON.stringify(body),
    }),
  });
  const result = await response.json();
  if (!response.ok) throw Object.assign(new Error(result.error || 'درخواست انجام نشد.'), {status: response.status});
  return result;
}

export function photoVersion(photo: Photo) {
  return photo.seen ?? `${photo.mtime}-${photo.size}`;
}

export function groupCountries(summary?: Summary) {
  const groups = new Map<string, Country>();
  for (const row of summary?.regions ?? []) {
    const group = groups.get(row.country) ?? {name: row.country, iso: row.iso, count: 0, regions: [] as Region[]};
    group.count += row.count;
    group.regions.push(row);
    groups.set(row.country, group);
  }
  return [...groups.values()].sort((a,b) => b.count - a.count || a.name.localeCompare(b.name, 'fa'));
}

const numberFormat = new Intl.NumberFormat('fa-IR', {maximumFractionDigits: 2});
export const num = (n: number) => numberFormat.format(n);
export const size = (n: number) => {
  const i = Math.max(0, Math.min(4, Math.floor(Math.log(n || 1) / Math.log(1024))));
  return num(n / (1024 ** i)) + ' ' + ['بایت', 'کیلوبایت', 'مگابایت', 'گیگابایت', 'ترابایت'][i];
};
const dateFormat = new Intl.DateTimeFormat('fa-IR', {day:'numeric', month:'long', year:'numeric'});
export const faDate = (date: string) => date ? dateFormat.format(new Date(date + 'T12:00:00')) : 'نامعلوم';
export function sprite(sample: number) {
  // A single, locally bundled sheet of synthetic examples, three columns by four rows.
  return {backgroundImage: 'url(/data/examples.png)', backgroundSize: '300% 400%',
    backgroundPosition: String((sample % 3) * 50) + '% ' + String(Math.floor(sample/3)*100/3) + '%'};
}
export function normalizeNumbers(text: string) {
  return text.replace(/[۰-۹]/g, c => String(c.charCodeAt(0) - 1776))
             .replace(/[٠-٩]/g, c => String(c.charCodeAt(0) - 1632)).replace('٫', '.');
}

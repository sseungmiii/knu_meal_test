function sortedShopsForMenu(shops, data, day, meal) {
  const meals = meal === 'ALL' ? ['조식', '중식', '석식'] : [meal];
  const hasMenu = shop => meals.some(type =>
    (data[shop]?.[day]?.[type]?.items?.length || 0) > 0);
  // Stable sort preserves the original order within each group; keep all cards.
  return [...shops].sort((a, b) => Number(hasMenu(b)) - Number(hasMenu(a)));
}

function currentMenuDay(now = new Date()) {
  const kst = new Date(now.getTime() + 9 * 60 * 60 * 1000);
  const weekday = ['일', '월', '화', '수', '목', '금', '토'][kst.getUTCDay()];
  const month = String(kst.getUTCMonth() + 1).padStart(2, '0');
  const day = String(kst.getUTCDate()).padStart(2, '0');
  return `${weekday}(${month}/${day})`;
}

function hasRegisteredWeek(data, now) {
  if (data.crawl_status !== 'success' || !data.shops?.length) return false;
  const monday = new Date(now.getTime() + 9 * 3600000);
  monday.setUTCHours(0, 0, 0, 0);
  monday.setUTCDate(monday.getUTCDate() - (monday.getUTCDay() + 6) % 7);
  const start = monday.getTime() - 9 * 3600000;
  const checked = Date.parse((data.last_checked || '').replace(' ', 'T') + '+09:00');
  if (!(checked >= start - 86400000 && checked <= now.getTime())) return false;
  const weekdays = Array.from({length: 5}, (_, day) => currentMenuDay(new Date(start + day * 86400000)));
  const normalize = day => day.replace(/\s/g, '');
  return weekdays.every(day => data.days?.some(label => normalize(label) === day)) &&
    data.shops.every(shop => {
      if (data.shop_status?.[shop]?.status === "unregistered") return true;
      const weekly = Object.fromEntries(Object.entries(data.data?.[shop] || {}).map(([day, meals]) => [normalize(day), meals]));
      return weekdays.every(day => Object.values(weekly[day] || {}).some(meal => meal.items?.length));
    });
}

function showMenuStatus(data) {
  const now = new Date();
  const todayKst = new Date(now.getTime() + 9 * 3600000).toISOString().slice(0, 10);
  const checked = data.last_checked || '';
  const messages = menuStatusMessages(data, now);
  const confirmed = data.crawl_status === 'success' && checked.startsWith(todayKst) && !messages.length;
  const status = document.getElementById('updatedAt');
  status.textContent = confirmed ? `오늘 식단 확인 완료 · ${checked.slice(11, 16)}`
    : hasRegisteredWeek(data, now) ? '이번 주 식단 등록 완료' : `최근 확인: ${checked.slice(0, 16) || '정보 없음'}`;
  const details = document.createElement('details');
  const summary = document.createElement('summary');
  summary.textContent = '식단 갱신 정보';
  details.append(summary, `내용 갱신: ${data.updated_at || '정보 없음'} · 최근 점검: ${checked || '정보 없음'} (한국 시간)`);
  status.appendChild(details);
  let banner = document.getElementById('noticeBanner');
  if (!banner) {
    banner = document.createElement('div');
    banner.id = 'noticeBanner';
    banner.setAttribute('role', 'status');
    banner.style.cssText = 'padding:12px;margin:12px 0;background:#fff3cd;color:#664d03;border-radius:8px;';
    document.querySelector('header').after(banner);
  }
  const target = document.getElementById('noticeText') || banner;
  target.textContent = messages.join(' ');
  banner.style.display = messages.length ? 'block' : 'none';
}

function menuStatusMessages(data, now = new Date()) {
  const parseStamp = value => value ? Date.parse(value.replace(' ', 'T') + '+09:00') : NaN;
  const messages = [];
  if (data.crawl_status === 'failed') messages.push('식단 원본을 확인하지 못했습니다. 저장된 식단은 표시 날짜를 확인해주세요.');
  if (data.crawl_status === 'partial') messages.push('일부 식당의 식단을 확인하지 못했습니다. 이전 식단이 포함될 수 있습니다.');
  const failed = Object.entries(data.shop_status || {}).filter(([, info]) => ['failed', 'partial'].includes(info.status)).map(([shop]) => shop);
  if (failed.length) messages.push(`확인 필요 식당: ${failed.join(', ')}`);
  const unregistered = Object.entries(data.shop_status || {}).filter(([, info]) =>
    info.status === 'unregistered').map(([shop]) => shop);
  if (unregistered.length) messages.push(`이번 주 식단 미등록: ${unregistered.join(', ')}`);
  const registeredWeek = hasRegisteredWeek(data, now);
  const checked = parseStamp(data.last_checked);
  if (!registeredWeek && (!Number.isFinite(checked) || checked > now.getTime() || now.getTime() - checked > 30 * 3600000)) {
    messages.push('최근 점검이 없거나 30시간 이상 지났습니다. 자동 수집 상태를 확인해주세요.');
  }
  const updated = parseStamp(data.updated_at);
  if (!Number.isFinite(updated)) messages.push('식단 갱신 시각을 확인할 수 없습니다.');
  else if (now.getTime() - updated > 8 * 86400000) messages.push('식단 내용이 8일 이상 변경되지 않았습니다. 표시된 날짜를 확인해주세요.');
  const today = currentMenuDay(now);
  const normalize = day => day.replace(/\s/g, '');
  const nextWeekSunday = today.startsWith('일') && data.is_next_week;
  const registeredWeekend = registeredWeek && /^[토일]/.test(today);
  if (!(data.days || []).some(day => normalize(day) === today) && !nextWeekSunday && !registeredWeekend) {
    messages.push('오늘 날짜가 식단에 없습니다. 휴무 또는 식단 등록 여부를 확인해주세요.');
  } else if (!nextWeekSunday && !registeredWeekend) {
    const missing = (data.shops || []).filter(shop => {
      if (unregistered.includes(shop) || failed.includes(shop)) return false;
      const weekly = data.data?.[shop] || {};
      const key = Object.keys(weekly).find(day => normalize(day) === today);
      return !Object.values(weekly[key] || {}).some(meal => meal.items?.length);
    });
    if (missing.length) messages.push(`오늘 식단 미등록: ${missing.join(', ')}. 휴무 여부를 확인해주세요.`);
  }
  if (data.notice && data.crawl_status !== 'failed' && !messages.includes(data.notice)) messages.push(data.notice);
  return messages;
}

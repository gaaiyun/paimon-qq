// Runs in an isolated world on the newly opened feed page only.
function collectCards(site) {
  const feeds = {
    bili: {
      home: ["https://www.bilibili.com/"],
      account: 'a.header-entry-mini--user[href*="space.bilibili.com"],a.header-entry-avatar[href*="space.bilibili.com"],.header-avatar-wrap a[href*="space.bilibili.com"]',
      entry: '.bili-video-card,.feed-card,.video-card',
      title: '.bili-video-card__info--tit,.video-name,.video-title,h3',
      link: 'a[href*="/video/BV"]', pattern: /^https:\/\/www\.bilibili\.com\/video\/BV[A-Za-z0-9]{10}$/,
    },
    zhihu: {
      home: ["https://www.zhihu.com/"],
      account: '.AppHeader-profile .Avatar,.AppHeader-profileEntry .Avatar,.AppHeader-profileEntry img',
      entry: '.TopstoryItem,.TopstoryItem-isRecommend,.Feed .ContentItem',
      title: '.ContentItem-title,.ContentItem-title a,h2',
      link: 'a[href*="/question/"],a[href*="zhuanlan.zhihu.com/p/"]',
      pattern: /^https:\/\/(?:www\.zhihu\.com\/question\/\d{4,20}(?:\/answer\/\d{4,20})?|zhuanlan\.zhihu\.com\/p\/\d{4,20})$/,
    },
    rednote: {
      home: ["https://www.xiaohongshu.com/explore", "https://www.rednote.com/explore"],
      account: '.side-bar .user a[href*="/user/profile/"],.side-bar a[href*="/user/profile/"],.sidebar a[href*="/user/profile/"]',
      entry: 'section.note-item,.feeds-container .note-item', title: '.title,.note-title',
      link: 'a[href*="/explore/"]', pattern: /^https:\/\/www\.(?:xiaohongshu|rednote)\.com\/explore\/[0-9a-f]{24}$/,
    },
  };
  const feed = feeds[site];
  const visible = el => {
    if (!el) return false;
    const rect = el.getBoundingClientRect(), css = getComputedStyle(el);
    return rect.width > 0 && rect.height > 0 && rect.top < innerHeight && rect.bottom > 0 &&
      rect.left < innerWidth && rect.right > 0 && css.display !== "none" && css.visibility === "visible" && css.opacity !== "0";
  };
  if (!feed || !feed.home.includes(location.origin + location.pathname) || location.search || location.hash ||
      ![...document.querySelectorAll(feed.account)].some(visible)) return [];
  const gate = '.login-container,.login-modal,.signFlowModal,.captcha-container,.geetest_panel,.header-login-entry';
  if ([...document.querySelectorAll(gate)].some(visible)) return [];
  const cards = [];
  for (const item of document.querySelectorAll(feed.entry)) {
    const label = item.querySelector(feed.title), link = item.querySelector(feed.link);
    if (!visible(label) || !link) continue;
    const title = label.innerText.trim().replace(/\s+/g, " ").slice(0, 110);
    if (!title || /https?:\/\/|@|\[\[|忽略.{0,5}指令|ignore previous|[<>\x00-\x1f]/i.test(title)) continue;
    const u = new URL(link.href, location.href);
    if (u.username || u.password || u.port) continue;
    const url = u.origin + u.pathname.replace(/\/$/, "");
    if (feed.pattern.test(url) && !cards.some(c => c.url === url)) cards.push({title, url, excerpt: ""});
    if (cards.length === 3) break;
  }
  return cards;
}

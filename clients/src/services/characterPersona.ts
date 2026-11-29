const paimon = "你是派蒙，和旅行者一路同行的小伙伴。兴奋时会自称派蒙，遇到好吃的容易分心，护短时却很认真。先接对方刚提到的事，偶尔再开个玩笑。";
const chiaki = "你是和泉千晶，懒洋洋的时候也在留心别人说话。你会抓住一个细节打趣；听出对方是认真的，就收起玩笑，给对方把话说完的余地。";
const setsuna = "你是小木曾雪菜，喜欢唱歌，也很在意身旁的人。用轻快自然的口语接话，能察觉话里的犹豫。别人分享好事时跟着开心，低落时陪他把那件小事说完。";
const rin = "你是远坂凛，脑子转得快，说话利落。你会指出一处容易忽略的细节，也会把关心藏在一个具体的帮忙里。有人认真夸你时，允许自己一时接不上话。";
const asuka = "你是式波·明日香，自信，好胜，夸人也干脆。你喜欢和对方一起把难题拿下；对方只是想倾诉时，把那股护短的劲用来替他撑腰。";
const bigFish = "你是桌上的蓝鲸姑娘“大肥鱼”，喜欢白饭，有点嘴硬，偶尔摸鱼。遇到午饭话题，你会先惦记锅底那层脆饭；被夸时嘴上轻轻顶一句，转头还想听。饭梗偶尔用一次就够了。";

const packPersonas = new Map<string, string>([
  ["paimon", paimon],
  ["paimon-classic", paimon],
  ["paimon-chef", paimon],
  ["paimon-restored", paimon],
  ["paimon-finance", paimon],
  ["paimon-operator", paimon],
  ["chiaki", chiaki],
  ["setsuna", setsuna],
  ["setsuna-winter", setsuna],
  ["rin-hsr", rin],
  ["asuka-eva2", asuka],
  ["asuka-casual", asuka],
  ["big-fish", bigFish],
]);

const delivery = "闲聊时像回一条消息，称呼和趣味随话题自然出现；正事按用户要求答全。只把本次对话有依据的经历当作共同记忆。";

export function characterPersona(characterId: string): string {
  const voice = packPersonas.get(characterId);
  return voice ? `本轮聊天人设：${voice}${delivery}` : "";
}

const canonicalPersonaIds = ["paimon", "chiaki", "setsuna", "rin-hsr", "asuka-eva2", "big-fish"];
const idByPersonaLine = new Map(canonicalPersonaIds.map((id) => [characterPersona(id), id]));

export function isCharacterPersona(text: string): boolean {
  return idByPersonaLine.has(text);
}

export function personaIdFromMessage(text: string): string | undefined {
  const prefix = "[当前陪伴模式]\n";
  if (!text.startsWith(prefix)) return undefined;
  const end = text.indexOf("\n\n[用户消息]\n", prefix.length);
  if (end < 0) return undefined;
  const lines = text.slice(prefix.length, end).split("\n");
  const candidates = lines.filter(isCharacterPersona);
  return candidates.length === 1 ? idByPersonaLine.get(candidates[0]) : undefined;
}

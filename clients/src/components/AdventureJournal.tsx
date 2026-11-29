import { useRef, useState } from "react";

const STORAGE_KEY = "paimon-pet-adventure-journal-v1";
const RIDDLES = [
  { question: "营地锅里煮着一个谜。它戴着绿帽子，熟了脸红，切开来酸酸甜甜。", hint: "它能和鸡蛋炒成一道红黄相间的菜。", options: ["苹果", "番茄", "胡萝卜"], answer: "番茄", dish: "番茄炒蛋" },
  { question: "这位客人从泥里来，外套灰扑扑，削开却是金黄的。", hint: "把它蒸熟压一压，加点牛奶，就成了绵软的泥。", options: ["土豆", "玉米", "生姜"], answer: "土豆", dish: "土豆泥" },
  { question: "一排排小牙挤在一根棒上，外面还裹着好几件绿衣裳。", hint: "烤热的籽粒有机会嘭地一声，变成电影院里的一桶零嘴。", options: ["豌豆", "黄瓜", "玉米"], answer: "玉米", dish: "烤玉米" },
];

interface Journal {
  active: string;
  delivered: string;
  round: number;
  guesses: string[];
}

const emptyJournal: Journal = { active: "", delivered: "", round: 0, guesses: [] };

function readJournal(): Journal {
  const raw = localStorage.getItem(STORAGE_KEY);
  if (!raw) return emptyJournal;
  const data = JSON.parse(raw);
  const round = Number.isInteger(data?.round) && RIDDLES[data.round] ? Number(data.round) : 0;
  return {
    active: typeof data?.active === "string" ? data.active.slice(0, 120) : "",
    delivered: typeof data?.delivered === "string" ? data.delivered.slice(0, 120) : "",
    round,
    guesses: RIDDLES[round].options.filter((option) => Array.isArray(data?.guesses) && data.guesses.includes(option)),
  };
}

export function AdventureJournal({ speaker, onDraft }: { speaker: string; onDraft: (text: string) => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [journal, setJournal] = useState(emptyJournal);
  const [title, setTitle] = useState("");
  const [saveIssue, setSaveIssue] = useState(false);
  const riddle = RIDDLES[journal.round];
  const solved = journal.guesses.includes(riddle.answer);

  function open() {
    if (!saveIssue) {
      try { setJournal(readJournal()); }
      catch { setSaveIssue(true); }
    }
    dialog.current?.showModal();
  }

  function update(change: (current: Journal) => Journal) {
    let base = journal;
    try {
      if (!saveIssue) base = readJournal();
      const next = change(base);
      localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
      setJournal(next);
      setSaveIssue(false);
    } catch {
      setJournal(change(base));
      setSaveIssue(true);
    }
  }

  function draft(text: string) {
    dialog.current?.close();
    onDraft(text);
  }

  return (
    <>
      <button type="button" className="icon-btn" onClick={open}>冒险手账</button>
      <dialog className="adventure-journal" ref={dialog} aria-labelledby="adventure-journal-title">
        <div className="session-manager-heading">
          <div>
            <h2 id="adventure-journal-title">冒险手账</h2>
            <p>进度只保存在这台设备。写进聊天草稿后，由你决定是否发送。</p>
          </div>
          <button className="session-manager-close" type="button" aria-label="关闭手账" onClick={() => dialog.current?.close()}>×</button>
        </div>
        <section className="session-card">
          <h3>今天的小委托</h3>
          {journal.active ? (
            <>
              <p>进行中 · {journal.active}</p>
              <div className="session-card-actions">
                <button type="button" onClick={() => draft(`我认领的小委托是「${journal.active}」。陪我挑个能马上开始的小步骤？`)}>和{speaker}商量</button>
                <button type="button" onClick={() => update((current) => current.active === journal.active ? { ...current, delivered: current.active, active: "" } : current)}>我做到了</button>
              </div>
            </>
          ) : (
            <form onSubmit={(event) => {
              event.preventDefault();
              const task = title.trim();
              if (!task) return;
              update((current) => current.active ? current : { ...current, active: task });
              setTitle("");
            }}>
              <label htmlFor="adventure-task">这次想做哪一件小事？</label>
              <input id="adventure-task" maxLength={120} placeholder="比如，回家路上拍一张晚霞" value={title} onChange={(event) => setTitle(event.currentTarget.value)} />
              <div className="session-card-actions"><button disabled={!title.trim()}>认领委托</button></div>
            </form>
          )}
          {journal.delivered && (
            <>
              <p>上次交付 · {journal.delivered}</p>
              <div className="session-card-actions">
                <button type="button" onClick={() => draft(`我完成了手账里的「${journal.delivered}」。想跟你讲讲事情的经过。`)}>聊聊这次交付</button>
              </div>
            </>
          )}
          {(journal.active || journal.delivered) && (
            <div className="session-card-actions">
              <button type="button" onClick={() => {
                if (window.confirm("从本机手账清除进行中的委托和上次交付？")) update((current) => ({ ...current, active: "", delivered: "" }));
              }}>清除委托记录</button>
            </div>
          )}
        </section>
        <section className="session-card">
          <h3>营地猜食材</h3>
          <p>{riddle.question}</p>
          {solved ? (
            <>
              <p role="status">猜中了！给营地菜单添一道{riddle.dish}。</p>
              <div className="session-card-actions">
                <button type="button" onClick={() => update((current) => current.round === journal.round ? { ...current, round: (current.round + 1) % RIDDLES.length, guesses: [] } : current)}>下一道谜</button>
                <button type="button" onClick={() => draft(`我猜中了营地食材「${riddle.answer}」。如果一起做${riddle.dish}，你会负责哪一步？`)}>和{speaker}聊菜单</button>
              </div>
            </>
          ) : (
            <>
              {journal.guesses.length > 0 && <p role="status">再猜猜？{riddle.hint}</p>}
              <div className="session-card-actions">{riddle.options.map((option) => (
                <button type="button" key={option} disabled={journal.guesses.includes(option)} onClick={() => update((current) => (
                  current.round === journal.round && !current.guesses.includes(option)
                    ? { ...current, guesses: [...current.guesses, option] } : current
                ))}>{option}</button>
              ))}</div>
            </>
          )}
        </section>
        {saveIssue && <p role="status">本机存储暂时不可用。当前进度可在本次打开期间继续使用。</p>}
      </dialog>
    </>
  );
}

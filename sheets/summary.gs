/**
 * Сводка подтверждённых операций из двух листов без прав на запись.
 * @customfunction
 */
function NEWCOIN_SUMMARY(automatic, manual) {
  const denominations = [1, 2, 5, 10, 20];
  const originals = new Map();
  const corrections = new Map();
  const notes = [];
  for (const [rows, sheet] of [[automatic, "Авто"], [manual, "Ручной"]]) {
    rows.forEach((row, i) => {
      if (row[14] !== true) return;
      const id = String(row[0]).trim();
      const receipt = String(row[2]).trim().toUpperCase();
      const portion = Number(row[3]);
      const house = String(row[4]).trim().toUpperCase();
      const direction = row[5];
      const reverses = String(row[15] || "").trim();
      const counts = row.slice(6, 11);
      const sign = reverses ? -1 : 1;
      const valid = id && row[1] && receipt && house && Number.isInteger(portion) && portion > 0
        && ["приход", "выдача"].includes(direction) && counts.length === 5
        && counts.every(n => Number.isInteger(n) && n * sign >= 0)
        && counts.reduce((a, b) => a + b, 0) === row[11] && row[11] * sign > 0
        && counts.reduce((acc, n, j) => acc + n * denominations[j], 0) === row[12];
      if (!valid) {
        notes.push(["Ошибка строки " + sheet + " " + (i + 2), "", "", receipt]);
        return;
      }
      const key = receipt + "/" + portion;
      const record = {id, key, house, direction, counts, amount: row[12], reverses};
      const groups = reverses ? corrections : originals;
      const groupKey = reverses || key;
      if (!groups.has(groupKey)) groups.set(groupKey, []);
      groups.get(groupKey).push(record);
    });
  }

  const summaries = new Map();
  const baseById = new Map();
  const idKeys = new Map();
  for (const [groups, label] of [[originals, "порция"], [corrections, "сторно"]]) {
    for (const [key, rows] of groups) {
      for (const {id} of rows) {
        if (!idKeys.has(id)) idKeys.set(id, new Set());
        idKeys.get(id).add(label + key);
      }
    }
  }
  function signature(r) {
    return JSON.stringify([r.key, r.house, r.direction, r.counts]);
  }
  function choose(key, rows) {
    const fingerprints = new Set(rows.map(signature));
    if (fingerprints.size !== 1 || rows.some(row => idKeys.get(row.id).size !== 1)) {
      notes.push(["Конфликт", "", "", key]);
      return null;
    }
    if (rows.length > 1) notes.push(["Повтор учтён один раз", "", "", key]);
    return rows[0];
  }
  function accrue(r) {
    if (!summaries.has(r.house)) summaries.set(r.house, [0, 0]);
    summaries.get(r.house)[r.direction === "приход" ? 0 : 1] += r.amount;
  }
  for (const [key, rows] of originals) {
    const record = choose(key, rows);
    if (record) {
      rows.forEach(row => baseById.set(row.id, record));
      accrue(record);
    }
  }
  const applied = new Set();
  for (const [reference, rows] of corrections) {
    const record = choose(reference, rows);
    if (!record) continue;
    const base = baseById.get(reference);
    if (!base || base.key !== record.key || base.house !== record.house
        || base.direction !== record.direction
        || !base.counts.every((n, j) => n === -record.counts[j])) {
      notes.push(["Сторно требует сверки", "", "", reference]);
    } else if (applied.has(base.key)) {
      notes.push(["Сторно уже учтено", "", "", base.key]);
    } else {
      accrue(record);
      applied.add(base.key);
    }
  }
  return [["Дом / проверка", "Приход", "Выдача", "Ключ"],
          ...Array.from(summaries).sort().map(([house, [income, payout]]) => [house, income, payout, ""]),
          ...notes];
}

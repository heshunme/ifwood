const choices = document.querySelector("#choices");
if (choices) {
  const answers = document.querySelectorAll(".reading");
  const draft = document.querySelector("#draft");
  function showAnswer() {
    const selection = new FormData(choices);
    const passenger = selection.get("passenger");
    draft.textContent = passenger === "还没选"
      ? "这一稿，船票上还没有名字。"
      : `这一稿，你写下「${passenger}上船」。`;
    for (const answer of answers) {
      answer.hidden = answer.dataset.passenger !== passenger
        || answer.dataset.limit !== selection.get("limit");
    }
  }
  choices.addEventListener("change", showAnswer);
  window.addEventListener("pageshow", showAnswer);
  showAnswer();
  choices.hidden = false;
}

if (navigator.clipboard?.writeText) {
  for (const code of document.querySelectorAll("pre > .language-bash")) {
    const wrap = document.createElement("div");
    const block = code.parentElement;
    wrap.className = "command";
    block.before(wrap);
    const copy = document.createElement("button");
    copy.type = "button";
    copy.textContent = "复制";
    copy.setAttribute("aria-live", "polite");
    let reset;
    copy.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(code.textContent.trimEnd());
        copy.textContent = "已复制";
      } catch {
        const selection = window.getSelection();
        selection.selectAllChildren(code);
        copy.textContent = "已选中";
      }
      clearTimeout(reset);
      reset = setTimeout(() => { copy.textContent = "复制"; }, 2200);
    });
    wrap.append(block, copy);
  }
}

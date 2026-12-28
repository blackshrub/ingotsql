for (const button of document.querySelectorAll<HTMLButtonElement>('.copy')) {
  const text = button.previousElementSibling as HTMLElement;
  button.addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(text.textContent!); button.textContent = 'Copied'; }
    catch { getSelection()?.selectAllChildren(text); button.textContent = 'Selected'; }
    setTimeout(() => { button.textContent = 'Copy'; }, 1800);
  });
}

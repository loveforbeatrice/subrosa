'use strict';

/* ── Anlamlar (tip kayıt defteri) ────────────────────────
   Bir anlam yalnızca token etiketini değil, maskeli değerlerin nasıl
   karşılaştırılacağını da belirler: eşdeğerlik (normalize) ve aile (group). */

const normLabel = (name) => (name ? t(`norm.${name}`) : t('norm.none'));

function normOptions(selected, { allowNone = false } = {}) {
  const names = allowNone ? ['', ...state.normalizers] : state.normalizers;
  return names.map((name) =>
    `<option value="${esc(name)}" ${name === selected ? 'selected' : ''}>${esc(normLabel(name))}</option>`).join('');
}

/** Yeni anlam / anlam düzenleme formu. Kurucu ve anlamlar paneli ortak kullanır.
 *  @param {HTMLElement} container
 *  @param {{type?, label?, slug?, normalize?, group?}} prefill  kayıtlı bir tipse ad kilitlenir
 *  @param {(type: string) => void} onSaved
 */
function openTypeForm(container, prefill, onSaved) {
  const editing = Boolean(typeInfo(prefill.type));
  container.hidden = false;
  container.innerHTML = `
    <form class="tform">
      <div class="tform-grid">
        <label class="field"><span>${esc(t('types.fType'))}</span>
          <input name="type" required spellcheck="false" autocomplete="off" placeholder="REGION" value="${esc(prefill.type || '')}" ${editing ? 'readonly' : ''}></label>
        <label class="field"><span>${esc(t('types.fLabel'))}</span>
          <input name="label" spellcheck="false" autocomplete="off" placeholder="${esc(t('types.fLabelHint'))}" value="${esc(prefill.label || '')}"></label>
        <label class="field"><span>${esc(t('types.fSlug'))}</span>
          <input name="slug" spellcheck="false" autocomplete="off" placeholder="region" value="${esc(prefill.slug || (prefill.type ? defaultSlug(prefill.type) : ''))}"></label>
        <label class="field"><span>${esc(t('types.fNormalize'))}</span>
          <select name="normalize">${normOptions(prefill.normalize || 'text')}</select></label>
        <label class="field"><span>${esc(t('types.fGroup'))}</span>
          <select name="group">${normOptions(prefill.group || '', { allowNone: true })}</select></label>
      </div>
      <div class="row-gap">
        <button type="submit" class="btn btn-primary btn-sm">${icon('i-check')}<span>${esc(t('types.save'))}</span></button>
        <button type="button" class="btn btn-sm" data-cancel>${esc(t('common.cancel'))}</button>
      </div>
    </form>`;

  const form = $('form', container);
  let slugTouched = Boolean(prefill.slug);
  form.type.addEventListener('input', () => {
    form.type.value = form.type.value.toUpperCase().replace(/[\s-]+/g, '_');
    if (!slugTouched) form.slug.value = defaultSlug(form.type.value);
  });
  form.slug.addEventListener('input', () => { slugTouched = true; });
  $('[data-cancel]', form).addEventListener('click', () => closeTypeForm(container));
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const definition = Object.fromEntries(new FormData(form));
    if (!definition.slug) definition.slug = defaultSlug(definition.type);
    try {
      await post('/api/types', definition);
      toast(t('toast.typeSaved', { type: definition.type }));
      closeTypeForm(container);
      await loadTypes();
      onSaved?.(definition.type);
    } catch (err) {
      toast(err.message, 'bad');
    }
  });
  (editing ? form.label : form.type).focus();
}

function closeTypeForm(container) {
  container.hidden = true;
  container.innerHTML = '';
}

function typeStatus(ty) {
  if (!ty.builtin) return `<span class="badge">${esc(t('types.custom'))}</span>`;
  return ty.overridden ? `<span class="badge is-accent">${esc(t('types.overridden'))}</span>` : '';
}

function renderTypes() {
  $('#typesCount').textContent = state.types.length;
  $('#typesBody').innerHTML = state.types.map((ty) => `
    <tr>
      <td class="mono">${esc(ty.type)}</td>
      <td>${esc(meaningLabel(ty.type))} ${typeStatus(ty)}</td>
      <td class="mono faint">${esc(ty.slug)}</td>
      <td>${esc(normLabel(ty.normalize))}</td>
      <td>${ty.group ? esc(normLabel(ty.group)) : '<span class="faint">—</span>'}</td>
      <td>
        <div class="row-actions is-visible">
          <button class="icon-btn" data-type-edit="${esc(ty.type)}" title="${esc(t('types.edit'))}" aria-label="${esc(t('types.edit'))}: ${esc(ty.type)}">${icon('i-edit')}</button>
          ${ty.overridden ? `<button class="icon-btn" data-type-reset="${esc(ty.type)}" title="${esc(t('types.reset'))}" aria-label="${esc(t('types.reset'))}: ${esc(ty.type)}">${icon('i-restore')}</button>` : ''}
          ${ty.builtin ? '' : `<button class="icon-btn" data-type-del="${esc(ty.type)}" title="${esc(t('rules.delete'))}" aria-label="${esc(t('rules.delete'))}: ${esc(ty.type)}">${icon('i-trash')}</button>`}
        </div>
      </td>
    </tr>`).join('')
    || `<tr><td colspan="6" class="faint">${esc(t('types.none'))}</td></tr>`;
}

async function removeType(type, { confirmFirst }) {
  if (confirmFirst && !await confirmDialog(t('dialog.deleteType'), t('dialog.deleteTypeBody', { type }), t('rules.delete'))) return;
  try {
    await api(`/api/types/${encodeURIComponent(type)}`, { method: 'DELETE' });
    toast(t(confirmFirst ? 'toast.typeDeleted' : 'toast.typeReset', { type }));
    loadTypes();
  } catch (err) {
    toast(err.message, 'bad');
  }
}

$('#typeNew').addEventListener('click', () => openTypeForm($('#typesForm'), {}));

$('#typesBody').addEventListener('click', (e) => {
  const edit = e.target.closest('[data-type-edit]');
  if (edit) {
    openTypeForm($('#typesForm'), typeInfo(edit.dataset.typeEdit) || {});
    $('#typesForm').scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    return;
  }
  const reset = e.target.closest('[data-type-reset]');
  if (reset) { removeType(reset.dataset.typeReset, { confirmFirst: false }); return; }
  const del = e.target.closest('[data-type-del]');
  if (del) removeType(del.dataset.typeDel, { confirmFirst: true });
});

document.addEventListener('typeschange', renderTypes);
document.addEventListener('languagechange', () => {
  renderTypes();
  // Açık form varsa etiketleri yeni dilde değil eski dilde kalır; kapatmak en temizi.
  closeTypeForm($('#typesForm'));
});

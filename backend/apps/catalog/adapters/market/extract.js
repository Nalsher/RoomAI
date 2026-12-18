// Adapted from marketplace-mcp c9275c8, session.py (MIT, see LICENSE).
// Return only public product fields, never cookies, addresses or page source.
({card, limit}) => {
  const clean = value => (value || '').replace(/\s+/gu, ' ').trim();
  const zone = node => {
    try { return JSON.parse(node?.getAttribute('data-zone-data') || '{}') || {}; }
    catch { return {}; }
  };
  const header = document.querySelector('[data-zone-name="deliveryPoint"], [data-auto="GLOBAL_DELIVERY_POINT_DATA_AUTO"]');
  const label = clean(header?.textContent);
  const city = label.split(/[•·]/)[0].trim();
  const needsAddress = /укажите адрес|выберите адрес/i.test(label) || zone(header).selectedDeliveryType === 'region';
  const context = {city, needsAddress, rows: []};

  function prices(root, data) {
    if (!root) return {};
    // Keep crossed-out text separate even when nested in a current price.
    const crossed = [];
    function currentText(node) {
      if (node.nodeType === Node.TEXT_NODE) return node.nodeValue;
      if (node.nodeType !== Node.ELEMENT_NODE) return '';
      if (node.matches('del,s,strike,[data-auto="snippet-price-old"],[data-auto="oldPrice"]') ||
          getComputedStyle(node).textDecorationLine.includes('line-through')) {
        crossed.push(clean(node.textContent));
        return '';
      }
      return [...node.childNodes].map(currentText).join(' ');
    }
    const bank = (data.additionalPrices || []).filter(p => p.priceType === 'yaBank');
    return {text: clean(currentText(root)), crossed, bank: bank.map(p => p.priceValue)};
  }
  if (!card) {
    const seen = new Set();
    for (const link of document.querySelectorAll('a[data-auto="snippet-link"]')) {
      const title = clean(link.innerText);
      if (!title || /^(Цена|Рейтинг|Оценок|Купить|В корзину|[\d ]+\s*₽)/i.test(title)) continue;
      if (!/^\/card\/[^/]+\/\d+\/?$/.test(link.pathname)) continue;
      let root = link.closest('[data-zone-name="productSnippet"], article');
      if (!root) {
        let node = link;
        for (let i = 0; i < 8 && node; i++, node = node.parentElement) {
          if (node.querySelector('[data-auto="snippet-price"]')) { root = node; break; }
        }
        if (!root || new Set([...root.querySelectorAll('a[data-auto="snippet-link"]')].map(a=>a.pathname)).size !== 1) continue;
      }
      if (seen.has(root)) continue;
      seen.add(root);
      const data = zone(root);
      const img = root.querySelector('img');
      context.rows.push({
        title, url: link.href, sku: data.marketSku, offer: data.wareId,
        variant: data.variantId, available: data.isAvailable,
        image: img?.currentSrc || img?.src,
        prices: prices(root.querySelector('[data-auto="snippet-price"]'), data)
      });
      if (context.rows.length >= limit) break;
    }
    context.empty = /ничего не нашлось|ничего не найдено/i.test(document.body.innerText);
    return context;
  }

  const queue = [];
  for (const script of document.querySelectorAll('script[type="application/ld+json"]')) {
    try { queue.push(...[JSON.parse(script.textContent)].flat()); } catch {}
  }
  const products = [];
  while (queue.length) {
    const value = queue.shift();
    if (!value || typeof value !== 'object') continue;
    if ([value['@type']].flat().some(t => String(t).toLowerCase() === 'product')) products.push(value);
    if (Array.isArray(value['@graph'])) queue.push(...value['@graph']);
  }
  // Never mix recommendation prices into the selected product.
  const product = products.length === 1 ? products[0] : null;
  if (!product) return context;
  const offers = [product.offers].flat().filter(o => o && o['@type'] === 'Offer');
  const offer = offers.length === 1 ? offers[0] : null;
  const image = [product.image].flat()[0];
  const roots = [...document.querySelectorAll('[data-auto="mainPrice"],[data-auto="product-price"]')]
      .filter(el => !el.closest('[data-zone-name="productSnippet"]'));
  const root = roots.length === 1 && offers.length <= 1 ? roots[0] : null;
  const data = zone(root);
  context.rows.push({
    title: clean(product.name || document.querySelector('h1')?.innerText),
    sku: data.marketSku || product.sku, variant: data.variantId || product.variantId,
    offer: data.wareId || offer?.offerId, url: location.href,
    schemaSku: product.sku, schemaOffer: offer?.offerId,
    image: typeof image === 'string' ? image : image?.url,
    availability: offer?.availability,
    prices: prices(root, data)
  });
  return context;
}

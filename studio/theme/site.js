/**
 * dfy Studio Theme: 纸本旅行手帐 (site.js)
 * 契约版本: 2026-11
 * 特性: 原生单文件、无外部依赖、ES2020、渐进增强、可访问性支持
 */

(() => {
  'use strict';

  // --- 工具函数 ---
  const prefersReducedMotion = () => {
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  };

  const isEditable = (el) => {
    if (!el) return false;
    const tag = el.tagName.toLowerCase();
    return tag === 'input' || tag === 'textarea' || tag === 'select' || el.isContentEditable;
  };

  // 标记 JS 已激活，供 CSS 启用抽屉等交互样式
  document.body.classList.add('js-enabled');

  const isJournal = document.body.classList.contains('journal');

  /* ==========================================================================
     1. 全局灯箱模块 (Lightbox)
     - 点击 .shot 打开全屏大图 (href 指向原图)
     - Esc / 点背景关闭
     - 左右方向键在当前条目的图集之间切换
     - 竖长条图纵向可滚动看全，绝不缩成细线
     ========================================================================== */

  class Lightbox {
    constructor() {
      this.currentShots = [];
      this.currentIndex = 0;
      this.isOpen = false;
      this.lastFocusedEl = null;
      this.touchStartX = 0;
      this.touchStartY = 0;
      this._scrollLock = null;

      this._buildDOM();
      this._bindEvents();
    }

    _buildDOM() {
      this.el = document.createElement('div');
      this.el.className = 'theme-lightbox';
      this.el.setAttribute('role', 'dialog');
      this.el.setAttribute('aria-modal', 'true');
      this.el.setAttribute('aria-label', '作品原图全屏预览');
      this.el.hidden = true;

      this.el.innerHTML = `
        <div class="theme-lightbox-bar">
          <div class="theme-lightbox-meta">
            <span class="theme-lightbox-counter" aria-live="polite"></span>
            <p class="theme-lightbox-alt" hidden></p>
          </div>
          <button type="button" class="theme-lightbox-btn theme-lightbox-close" aria-label="关闭预览 (Esc)">✕</button>
        </div>
        <button type="button" class="theme-lightbox-btn theme-lightbox-nav theme-lightbox-prev" aria-label="上一张 (←)">‹</button>
        <button type="button" class="theme-lightbox-btn theme-lightbox-nav theme-lightbox-next" aria-label="下一张 (→)">›</button>
        <div class="theme-lightbox-stage">
          <img class="theme-lightbox-img" src="" alt="">
        </div>
      `;

      document.body.appendChild(this.el);

      this.counter = this.el.querySelector('.theme-lightbox-counter');
      this.alt = this.el.querySelector('.theme-lightbox-alt');
      this.closeBtn = this.el.querySelector('.theme-lightbox-close');
      this.prevBtn = this.el.querySelector('.theme-lightbox-prev');
      this.nextBtn = this.el.querySelector('.theme-lightbox-next');
      this.stage = this.el.querySelector('.theme-lightbox-stage');
      this.img = this.el.querySelector('.theme-lightbox-img');
    }

    _bindEvents() {
      // 委托点击页内所有 .shot 链接；手写页的裸图片也进同一盏灯箱
      document.addEventListener('click', (e) => {
        const shot = e.target.closest('a.shot');
        if (shot) {
          // 如果用户按住修饰键想新标签打开，不拦截
          if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
          e.preventDefault();
          this.open(shot);
          return;
        }

        if (!document.body.classList.contains('paper')) return;
        const img = e.target.closest('img');
        if (!img || !img.closest('main') || !this._zoomable(img)) return;
        if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
        e.preventDefault();
        this.openPaper(img);
      });

      document.addEventListener('keydown', (e) => {
        if (this.isOpen || !document.body.classList.contains('paper')) return;
        if (e.key !== 'Enter' && e.key !== ' ') return;
        const img = document.activeElement;
        if (!img || img.tagName !== 'IMG' || !img.closest('main')) return;
        if (!this._zoomable(img)) return;
        e.preventDefault();
        this.openPaper(img);
      });

      // 关闭与切换按钮
      this.closeBtn.addEventListener('click', () => this.close());
      this.prevBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        this.prev();
      });
      this.nextBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        this.next();
      });

      // 点击背景遮罩关闭 (点在 stage 区域且非图片本身)
      this.stage.addEventListener('click', (e) => {
        if (e.target === this.stage) {
          this.close();
        }
      });

      // 键盘导航 (Esc / ArrowLeft / ArrowRight)
      window.addEventListener('keydown', (e) => {
        if (!this.isOpen) return;

        if (e.key === 'Escape') {
          e.preventDefault();
          this.close();
        } else if (e.key === 'ArrowLeft') {
          e.preventDefault();
          this.prev();
        } else if (e.key === 'ArrowRight') {
          e.preventDefault();
          this.next();
        }
      });

      // 移动端左右滑动手势切换
      this.stage.addEventListener('touchstart', (e) => {
        if (e.touches.length === 1) {
          this.touchStartX = e.touches[0].clientX;
          this.touchStartY = e.touches[0].clientY;
        }
      }, { passive: true });

      this.stage.addEventListener('touchend', (e) => {
        if (e.changedTouches.length === 1) {
          const deltaX = e.changedTouches[0].clientX - this.touchStartX;
          const deltaY = e.changedTouches[0].clientY - this.touchStartY;
          // 水平位移显著大于垂直位移时触发
          if (Math.abs(deltaX) > 45 && Math.abs(deltaX) > Math.abs(deltaY) * 1.5) {
            if (deltaX > 0) {
              this.prev();
            } else {
              this.next();
            }
          }
        }
      }, { passive: true });
    }

    _packShot(shot) {
      const thumb = shot.querySelector('img');
      return {
        url: shot.getAttribute('href') || '',
        alt: thumb ? (thumb.getAttribute('alt') || '') : ''
      };
    }

    // 包在链向别的页的 <a> 里的图，跟着链接走；指向自己或裸图才进灯箱
    _zoomable(img) {
      const anchor = img.closest('a');
      if (!anchor || anchor.classList.contains('shot')) return true;
      const href = anchor.getAttribute('href') || '';
      const src = img.getAttribute('src') || '';
      if (!href || href === src) return true;
      return /\.(avif|gif|jpe?g|png|svg|webp)(?:[?#].*)?$/i.test(href);
    }

    _show() {
      this.isOpen = true;
      this.el.hidden = false;

      // 强制触发重绘后添加打开类以产生平滑过渡
      requestAnimationFrame(() => {
        this.el.classList.add('is-open');
        this.closeBtn.focus();
      });

      this._lockScroll();
      this._renderCurrent();
    }

    open(activeShot) {
      this.lastFocusedEl = document.activeElement;

      // 找到所属条目 (.entry)，获取当前条目内的所有图片
      const entry = activeShot.closest('.entry');
      const nodes = entry ? Array.from(entry.querySelectorAll('a.shot')) : [activeShot];
      this.currentShots = nodes.map((node) => this._packShot(node));
      this.currentIndex = Math.max(0, nodes.indexOf(activeShot));
      this._show();
    }

    openPaper(img) {
      const nodes = Array.from(document.querySelectorAll('body.paper main img')).filter((node) => this._zoomable(node));
      this.lastFocusedEl = img;
      this.currentShots = nodes.map((node) => ({
        url: node.currentSrc || node.getAttribute('src') || '',
        alt: node.getAttribute('alt') || ''
      }));
      this.currentIndex = Math.max(0, nodes.indexOf(img));
      this._show();
    }

    close() {
      if (!this.isOpen) return;
      this.isOpen = false;
      this.el.classList.remove('is-open');
      this._unlockScroll();

      let settled = false;
      const finish = () => {
        if (settled || this.isOpen) return;
        settled = true;
        this.el.hidden = true;
        this.img.src = '';
        this.img.alt = '';
      };
      this.el.addEventListener('transitionend', function onEnd(ev) {
        if (ev.target !== this || ev.propertyName !== 'opacity') return;
        this.removeEventListener('transitionend', onEnd);
        finish();
      });
      window.setTimeout(finish, 400);

      if (this.lastFocusedEl && typeof this.lastFocusedEl.focus === 'function') {
        this.lastFocusedEl.focus({ preventScroll: true });
      }
    }

    _lockScroll() {
      if (this._scrollLock) return;
      const body = document.body;
      this._scrollLock = {
        scrollY: window.scrollY,
        overflow: body.style.overflow,
        position: body.style.position,
        top: body.style.top,
        left: body.style.left,
        right: body.style.right,
        width: body.style.width
      };
      body.classList.add('lightbox-open');
      body.style.overflow = 'hidden';
      body.style.position = 'fixed';
      body.style.top = `-${this._scrollLock.scrollY}px`;
      body.style.left = '0';
      body.style.right = '0';
      body.style.width = '100%';
    }

    _unlockScroll() {
      if (!this._scrollLock) return;
      const body = document.body;
      const y = this._scrollLock.scrollY;
      body.style.overflow = this._scrollLock.overflow;
      body.style.position = this._scrollLock.position;
      body.style.top = this._scrollLock.top;
      body.style.left = this._scrollLock.left;
      body.style.right = this._scrollLock.right;
      body.style.width = this._scrollLock.width;
      body.classList.remove('lightbox-open');
      this._scrollLock = null;
      const root = document.documentElement;
      const prev = root.style.scrollBehavior;
      root.style.scrollBehavior = 'auto';
      window.scrollTo(0, y);
      root.style.scrollBehavior = prev;
    }

    prev() {
      if (this.currentShots.length <= 1) return;
      this.currentIndex = (this.currentIndex - 1 + this.currentShots.length) % this.currentShots.length;
      this._renderCurrent();
    }

    next() {
      if (this.currentShots.length <= 1) return;
      this.currentIndex = (this.currentIndex + 1) % this.currentShots.length;
      this._renderCurrent();
    }

    _renderCurrent() {
      const shot = this.currentShots[this.currentIndex];
      if (!shot) return;

      const fullUrl = shot.url || '';
      const altText = shot.alt || '';

      this.img.src = fullUrl;
      this.img.alt = altText;

      // 竖长条图复位：使视口总是从图片顶部开始看
      this.stage.scrollTop = 0;

      const total = this.currentShots.length;
      this.counter.textContent = `第 ${this.currentIndex + 1} / 共 ${total} 张`;
      if (altText) {
        this.alt.hidden = false;
        this.alt.textContent = altText;
      } else {
        this.alt.textContent = '';
        this.alt.hidden = true;
      }
      this.el.classList.toggle('is-single', total < 2);
    }
  }

  const lightbox = new Lightbox();

  // 手写页的图不开 JS 时只是图。开了 JS 才能用键盘点开灯箱。
  if (document.body.classList.contains('paper')) {
    document.querySelectorAll('main img').forEach((img) => {
      if (img.closest('a') || img.hasAttribute('tabindex')) return;
      img.tabIndex = 0;
    });
  }

  /* ==========================================================================
     2. 合集页交互增强 (Journal Specific Features)
     - j / k 快捷键条目跳转 (无灯箱时 ↑ / ↓ 不拦截)
     - 时间线 IntersectionObserver 高亮当前项 (aria-current="true")
     - 滚动时平滑同步地址栏 hash (history.replaceState)
     - 窄屏抽屉目录与 .toc-toggle 按钮
     ========================================================================== */

  if (isJournal) {
    const entries = Array.from(document.querySelectorAll('.entries .entry'));
    const timeline = document.querySelector('.timeline');
    const timelineLinks = timeline ? Array.from(timeline.querySelectorAll('a[href^="#"]')) : [];

    // --- 2.1 快捷键导航: j / k ---
    window.addEventListener('keydown', (e) => {
      // 灯箱开启、正在输入或带有组合键时不干涉
      if (lightbox.isOpen || isEditable(document.activeElement)) return;
      if (e.ctrlKey || e.altKey || e.metaKey) return;

      const key = e.key.toLowerCase();
      if (key !== 'j' && key !== 'k') return;

      if (entries.length === 0) return;

      e.preventDefault();

      // 与 .entry 的 scroll-margin-top 对齐，block:start 才会落在留白之下
      const snap = parseFloat(getComputedStyle(entries[0]).scrollMarginTop) || 0;
      let targetIndex = -1;

      if (key === 'j') {
        for (let i = 0; i < entries.length; i++) {
          const rect = entries[i].getBoundingClientRect();
          if (rect.top > snap + 8) {
            targetIndex = i;
            break;
          }
        }
      } else if (key === 'k') {
        for (let i = entries.length - 1; i >= 0; i--) {
          const rect = entries[i].getBoundingClientRect();
          if (rect.top < snap - 8) {
            targetIndex = i;
            break;
          }
        }
      }

      if (targetIndex >= 0 && targetIndex < entries.length) {
        entries[targetIndex].scrollIntoView({
          behavior: prefersReducedMotion() ? 'auto' : 'smooth',
          block: 'start'
        });
      }
    });

    // 只滚时间线自己的滚动盒。scrollIntoView 会顺带滚整页，马上把整页拨回去。
    const revealInTimeline = (link) => {
      if (!timeline || !link) return;
      const wide = window.matchMedia('(min-width: 900px)').matches;
      const open = timeline.classList.contains('is-open');
      if (!wide && !open) return;
      const root = document.documentElement;
      const prev = root.style.scrollBehavior;
      root.style.scrollBehavior = 'auto';
      const x = window.scrollX;
      const y = window.scrollY;
      link.scrollIntoView({ block: 'nearest', inline: 'nearest', behavior: 'auto' });
      if (window.scrollX !== x || window.scrollY !== y) {
        window.scrollTo(x, y);
      }
      root.style.scrollBehavior = prev;
    };

    // --- 2.2 滚动监听与时间线联动 (IntersectionObserver + replaceState) ---
    let currentActiveId = '';

    const updateActiveEntry = (id) => {
      if (!id || id === currentActiveId) return;
      currentActiveId = id;

      // 更新时间线链接的高亮属性
      timelineLinks.forEach((link) => {
        const href = link.getAttribute('href');
        if (href === `#${id}`) {
          link.setAttribute('aria-current', 'true');
          revealInTimeline(link);
        } else {
          link.removeAttribute('aria-current');
        }
      });

      // 更新地址栏 hash，不产生多余的历史记录栈
      if (window.location.hash !== `#${id}`) {
        try {
          history.replaceState(null, '', `#${id}`);
        } catch (_) {
          // 容错: 部分沙箱环境可能禁止 replaceState
        }
      }
    };

    if ('IntersectionObserver' in window && entries.length > 0) {
      const inBand = new Set();
      const observer = new IntersectionObserver(
        (entryList) => {
          entryList.forEach((item) => {
            if (item.isIntersecting) inBand.add(item.target);
            else inBand.delete(item.target);
          });
          if (inBand.size === 0) return;
          // 取此刻最靠上的一个。很高的条目会一直占着这条带，直到它离开。
          const ranked = Array.from(inBand).sort(
            (a, b) => a.getBoundingClientRect().top - b.getBoundingClientRect().top
          );
          updateActiveEntry(ranked[0].id);
        },
        {
          // 视口上沿 30% 到下沿 60% 之间的一条带。很高的条目只要穿过这条带就算当前，
          // 不能用 0.25 这类比例阈值：条目比视口高时，那个比例永远达不到。
          rootMargin: '-30% 0px -60% 0px',
          threshold: 0
        }
      );

      entries.forEach((entry) => observer.observe(entry));
    }

    // --- 2.3 点击时间线链接平滑滚动 ---
    if (timeline) {
      timeline.addEventListener('click', (e) => {
        const link = e.target.closest('a[href^="#"]');
        if (!link) return;

        const targetId = link.getAttribute('href').slice(1);
        const targetEntry = document.getElementById(targetId);
        if (!targetEntry) return;

        e.preventDefault();
        targetEntry.scrollIntoView({
          behavior: prefersReducedMotion() ? 'auto' : 'smooth',
          block: 'start'
        });

        updateActiveEntry(targetId);

        // 如果处于窄屏抽屉打开状态，跳转后自动关闭抽屉
        closeDrawer();
      });
    }

    // --- 2.4 窄屏抽屉模式 (<900px) ---
    // 动态生成 .toc-toggle 按钮与遮罩层
    let tocBtn = null;
    let backdrop = null;

    const closeDrawer = () => {
      if (!timeline) return;
      timeline.classList.remove('is-open');
      if (backdrop) backdrop.classList.remove('is-open');
      if (tocBtn) tocBtn.setAttribute('aria-expanded', 'false');
      if (!lightbox.isOpen) {
        document.body.style.overflow = '';
      }
    };

    const openDrawer = () => {
      if (!timeline) return;
      timeline.classList.add('is-open');
      if (backdrop) backdrop.classList.add('is-open');
      if (tocBtn) tocBtn.setAttribute('aria-expanded', 'true');
      document.body.style.overflow = 'hidden';
    };

    if (timeline) {
      timeline.setAttribute('id', 'site-timeline');

      // 动态插入目录抽屉控制按钮
      tocBtn = document.createElement('button');
      tocBtn.type = 'button';
      tocBtn.className = 'toc-toggle';
      tocBtn.setAttribute('aria-expanded', 'false');
      tocBtn.setAttribute('aria-controls', 'site-timeline');
      tocBtn.setAttribute('aria-label', '打开目录');
      tocBtn.innerHTML = `
        <span aria-hidden="true">§</span>
        <span>目录</span>
      `;
      document.body.appendChild(tocBtn);

      // 动态插入背景遮罩
      backdrop = document.createElement('div');
      backdrop.className = 'toc-backdrop';
      backdrop.setAttribute('aria-hidden', 'true');
      document.body.appendChild(backdrop);

      // 在抽屉内前置标题与关闭按钮
      const drawerHeader = document.createElement('div');
      drawerHeader.className = 'toc-drawer-header';
      drawerHeader.innerHTML = `
        <span class="toc-drawer-title">按走的顺序</span>
        <button type="button" class="toc-drawer-close" aria-label="关闭目录">✕</button>
      `;
      timeline.insertBefore(drawerHeader, timeline.firstChild);

      const drawerCloseBtn = drawerHeader.querySelector('.toc-drawer-close');
      if (drawerCloseBtn) {
        drawerCloseBtn.addEventListener('click', closeDrawer);
      }

      tocBtn.addEventListener('click', () => {
        const isOpen = timeline.classList.contains('is-open');
        if (isOpen) {
          closeDrawer();
        } else {
          openDrawer();
        }
      });

      backdrop.addEventListener('click', closeDrawer);

      // Esc 键关闭抽屉
      window.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && timeline.classList.contains('is-open')) {
          e.preventDefault();
          closeDrawer();
        }
      });

      // 视口变宽时自动恢复
      window.addEventListener('resize', () => {
        if (window.innerWidth >= 900 && timeline.classList.contains('is-open')) {
          closeDrawer();
        }
      });
    }
  }

  /* ==========================================================================
     3. 地图 (figure.atlas)
     - 地区按钮来自 data-regions，点了平滑改 viewBox
     - 点的半径按 viewBox 和屏幕像素之比保持大约 --pin-size
     - 列表和点用 data-entry 互相高亮；悬停点时就地显示标题
     ========================================================================== */

  const atlas = document.querySelector('figure.atlas');
  if (atlas) {
    const svg = atlas.querySelector('svg');
    const page = atlas.closest('.atlas-page') || document;
    if (svg && !svg.getAttribute('preserveAspectRatio')) {
      svg.setAttribute('preserveAspectRatio', 'xMidYMid meet');
    }

    const svgNS = 'http://www.w3.org/2000/svg';
    const pins = svg ? Array.from(svg.querySelectorAll('a.pin')) : [];
    const placeItems = Array.from(page.querySelectorAll('.places li[data-entry]'));

    pins.forEach((pin) => {
      const title = pin.querySelector('title');
      const text = title ? title.textContent.trim() : '';
      if (text && !pin.hasAttribute('aria-label')) pin.setAttribute('aria-label', text);
      const circle = pin.querySelector('circle');
      if (!circle) return;
      const hit = document.createElementNS(svgNS, 'circle');
      hit.setAttribute('class', 'hit');
      hit.setAttribute('cx', circle.getAttribute('cx') || '0');
      hit.setAttribute('cy', circle.getAttribute('cy') || '0');
      pin.insertBefore(hit, circle);
    });

    const rootStyle = () => getComputedStyle(document.documentElement);
    const pxVar = (name, fallback) => {
      const n = parseFloat(rootStyle().getPropertyValue(name));
      return Number.isFinite(n) ? n : fallback;
    };

    const pixelsPerUnit = () => {
      if (!svg) return 0;
      const rect = svg.getBoundingClientRect();
      const vb = svg.viewBox.baseVal;
      if (!rect.width || !rect.height || !vb.width || !vb.height) return 0;
      return Math.min(rect.width / vb.width, rect.height / vb.height);
    };

    const fitPins = () => {
      const ppu = pixelsPerUnit();
      if (!ppu) return;
      const r = (pxVar('--pin-size', 6) / 2) / ppu;
      const hitR = (pxVar('--pin-hit', 16) / 2) / ppu;
      pins.forEach((pin) => {
        const visual = pin.querySelector('circle:not(.hit)');
        const hit = pin.querySelector('circle.hit');
        if (visual) visual.setAttribute('r', r.toFixed(3));
        if (hit) hit.setAttribute('r', hitR.toFixed(3));
      });
    };

    const tip = document.createElement('div');
    tip.className = 'pin-tip';
    tip.hidden = true;
    atlas.appendChild(tip);

    const hideTip = () => {
      tip.hidden = true;
      tip.classList.remove('is-below');
    };

    const showTip = (pin) => {
      if (!svg) return;
      const circle = pin.querySelector('circle:not(.hit)');
      const text = pin.getAttribute('aria-label') || '';
      if (!circle || !text) {
        hideTip();
        return;
      }
      const point = svg.createSVGPoint();
      point.x = circle.cx.baseVal.value;
      point.y = circle.cy.baseVal.value;
      // 用 svg 的变换，不用圆自己的。悬停时圆会放大，它的 CTM 会把坐标带偏。
      const ctm = svg.getScreenCTM();
      if (!ctm) return;
      const at = point.matrixTransform(ctm);
      const box = atlas.getBoundingClientRect();
      const localY = at.y - box.top;
      tip.textContent = text;
      tip.hidden = false;
      tip.classList.toggle('is-below', localY < 40);
      tip.style.left = `${at.x - box.left}px`;
      tip.style.top = `${localY}px`;
    };

    const highlight = (id) => {
      pins.forEach((pin) => pin.classList.toggle('is-hot', !!id && pin.dataset.entry === id));
      placeItems.forEach((item) => item.classList.toggle('is-hot', !!id && item.dataset.entry === id));
    };

    let hoverPin = null;
    let hoverItem = null;
    let focusPin = null;
    let focusItem = null;
    const paint = () => {
      const id = (hoverPin && hoverPin.dataset.entry)
        || (hoverItem && hoverItem.dataset.entry)
        || (focusPin && focusPin.dataset.entry)
        || (focusItem && focusItem.dataset.entry)
        || '';
      highlight(id);
      const pin = hoverPin || (hoverItem ? null : focusPin);
      if (pin) showTip(pin);
      else hideTip();
    };

    pins.forEach((pin) => {
      pin.addEventListener('pointerenter', () => {
        hoverPin = pin;
        paint();
      });
      pin.addEventListener('pointerleave', () => {
        if (hoverPin === pin) hoverPin = null;
        paint();
      });
      pin.addEventListener('focus', () => {
        focusPin = pin;
        paint();
      });
      pin.addEventListener('blur', () => {
        if (focusPin === pin) focusPin = null;
        paint();
      });
    });

    placeItems.forEach((item) => {
      item.addEventListener('pointerenter', () => {
        hoverItem = item;
        paint();
      });
      item.addEventListener('pointerleave', () => {
        if (hoverItem === item) hoverItem = null;
        paint();
      });
      item.addEventListener('focusin', () => {
        focusItem = item;
        paint();
      });
      item.addEventListener('focusout', () => {
        if (focusItem === item) focusItem = null;
        paint();
      });
    });

    let panToken = 0;
    const setViewBox = (box) => {
      const n = (v) => (Math.round(v * 100) / 100).toString();
      svg.setAttribute('viewBox', `${n(box.x)} ${n(box.y)} ${n(box.w)} ${n(box.h)}`);
      fitPins();
      if (hoverPin) showTip(hoverPin);
    };

    const panTo = (box) => {
      if (!svg) return;
      const end = { x: +box[0], y: +box[1], w: +box[2], h: +box[3] };
      if (![end.x, end.y, end.w, end.h].every(Number.isFinite) || end.w <= 0 || end.h <= 0) return;
      const token = ++panToken;
      const from = svg.viewBox.baseVal;
      const start = { x: from.x, y: from.y, w: from.width, h: from.height };
      hoverPin = null;
      hideTip();
      if (prefersReducedMotion()) {
        setViewBox(end);
        return;
      }
      const dur = pxVar('--map-pan', 520);
      if (dur <= 0) {
        setViewBox(end);
        return;
      }
      const t0 = performance.now();
      const step = () => {
        if (token !== panToken) return;
        // 跟 t0 用同一只钟，并夹在 0–1。回调时间戳偶尔会倒一下，不夹就会把地图甩出纸外。
        const t = Math.min(1, Math.max(0, (performance.now() - t0) / dur));
        const e = t < 0.5 ? 2 * t * t : 1 - ((-2 * t + 2) ** 2) / 2;
        setViewBox({
          x: start.x + (end.x - start.x) * e,
          y: start.y + (end.y - start.y) * e,
          w: start.w + (end.w - start.w) * e,
          h: start.h + (end.h - start.h) * e
        });
        if (t < 1) requestAnimationFrame(step);
      };
      requestAnimationFrame(step);
    };

    let regions = null;
    try {
      regions = JSON.parse(atlas.getAttribute('data-regions') || 'null');
    } catch (_) {
      regions = null;
    }
    if (regions && typeof regions === 'object' && !Array.isArray(regions)) {
      const names = Object.keys(regions).filter((name) => Array.isArray(regions[name]) && regions[name].length >= 4);
      if (names.length && svg) {
        const nav = document.createElement('nav');
        nav.className = 'regions';
        nav.setAttribute('aria-label', '地区');
        const buttons = names.map((name) => {
          const button = document.createElement('button');
          button.type = 'button';
          button.textContent = name;
          button.setAttribute('aria-pressed', 'false');
          button.addEventListener('click', () => {
            buttons.forEach((other) => other.setAttribute('aria-pressed', other === button ? 'true' : 'false'));
            panTo(regions[name]);
          });
          nav.appendChild(button);
          return button;
        });
        atlas.insertBefore(nav, svg);

        const vb = svg.viewBox.baseVal;
        const near = (a, b) => Math.abs(a - (+b)) < 0.6;
        let current = 0;
        names.forEach((name, index) => {
          const box = regions[name];
          if (near(vb.x, box[0]) && near(vb.y, box[1]) && near(vb.width, box[2]) && near(vb.height, box[3])) {
            current = index;
          }
        });
        buttons[current].setAttribute('aria-pressed', 'true');
      }
    }

    fitPins();
    if (svg && 'ResizeObserver' in window) {
      const observer = new ResizeObserver(() => fitPins());
      observer.observe(svg);
    } else {
      window.addEventListener('resize', fitPins);
    }
  }
})();

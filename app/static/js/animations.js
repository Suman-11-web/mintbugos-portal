/**
 * GSAP 3.12.5 + ScrollTrigger Motion Engine
 * - Uses gsap.context() with clean teardown on pagehide/beforeunload
 * - Respects prefers-reduced-motion
 * - Mobile-friendly transforms (GPU-composited y/opacity/scale only)
 */
(function () {
  'use strict';

  var activeCtx = null;

  function initAnimations() {
    if (typeof window.gsap === 'undefined') return;
    if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      return;
    }

    if (typeof window.ScrollTrigger !== 'undefined') {
      window.gsap.registerPlugin(window.ScrollTrigger);
    }

    if (activeCtx) {
      activeCtx.revert();
      activeCtx = null;
    }

    activeCtx = window.gsap.context(function () {
      // 1. Cinematic Hero Text Reveal & Staggered Metrics
      var heroEls = document.querySelectorAll('[data-hero-reveal]');
      if (heroEls.length) {
        window.gsap.from(heroEls, {
          y: 28,
          opacity: 0,
          duration: 0.85,
          stagger: 0.11,
          ease: 'power3.out',
          clearProps: 'transform,opacity'
        });
      }

      var heroStagger = document.querySelectorAll('[data-hero-stagger] > *');
      if (heroStagger.length) {
        window.gsap.from(heroStagger, {
          y: 20,
          opacity: 0,
          duration: 0.7,
          stagger: 0.08,
          delay: 0.25,
          ease: 'power2.out',
          clearProps: 'transform,opacity'
        });
      }

      // 2. Smooth Scroll-Triggered Section Reveals
      if (typeof window.ScrollTrigger !== 'undefined') {
        document.querySelectorAll('[data-scroll-reveal]').forEach(function (el) {
          window.gsap.from(el, {
            y: 30,
            opacity: 0,
            duration: 0.8,
            ease: 'power3.out',
            clearProps: 'transform,opacity',
            scrollTrigger: {
              trigger: el,
              start: 'top 86%',
              once: true
            }
          });
        });

        // 3. Staggered Feature / Architecture Cards
        document.querySelectorAll('[data-card-group]').forEach(function (group) {
          var cards = group.querySelectorAll('[data-card]');
          if (!cards.length) return;
          window.gsap.from(cards, {
            y: 34,
            opacity: 0,
            duration: 0.75,
            stagger: 0.12,
            ease: 'power3.out',
            clearProps: 'transform,opacity',
            scrollTrigger: {
              trigger: group,
              start: 'top 84%',
              once: true
            }
          });
        });

        // 4. Product & Checkout Card Entrances
        var productCards = document.querySelectorAll('[data-product-card]');
        if (productCards.length) {
          window.gsap.from(productCards, {
            y: 32,
            opacity: 0,
            scale: 0.985,
            duration: 0.85,
            stagger: 0.14,
            ease: 'power3.out',
            clearProps: 'transform,opacity',
            scrollTrigger: {
              trigger: productCards[0],
              start: 'top 86%',
              once: true
            }
          });
        }

        // 5. Subtle Background Parallax (desktop only for mobile battery/perf)
        if (window.innerWidth > 768) {
          document.querySelectorAll('[data-parallax]').forEach(function (orb) {
            var factor = parseFloat(orb.getAttribute('data-parallax') || '0.15');
            window.gsap.to(orb, {
              y: factor * 240,
              ease: 'none',
              scrollTrigger: {
                trigger: document.body,
                start: 'top top',
                end: 'bottom bottom',
                scrub: 1.2
              }
            });
          });
        }
      }

      // 6. Purchase Success Page Smooth Reveal
      var successEls = document.querySelectorAll('[data-success-reveal]');
      if (successEls.length) {
        window.gsap.from(successEls, {
          y: 26,
          opacity: 0,
          scale: 0.98,
          duration: 0.8,
          stagger: 0.12,
          ease: 'power3.out',
          clearProps: 'transform,opacity'
        });
      }

      // 7. Admin Dashboard KPI Entrance
      var kpis = document.querySelectorAll('[data-kpi]');
      if (kpis.length) {
        window.gsap.from(kpis, {
          y: 18,
          opacity: 0,
          duration: 0.6,
          stagger: 0.07,
          ease: 'power2.out',
          clearProps: 'transform,opacity'
        });
      }

      // 8. Premium Button Hover Micro-Interactions
      document.querySelectorAll('[data-magnetic]').forEach(function (btn) {
        btn.addEventListener('mouseenter', function () {
          window.gsap.to(btn, { y: -2, scale: 1.015, duration: 0.22, ease: 'power2.out' });
        });
        btn.addEventListener('mouseleave', function () {
          window.gsap.to(btn, { y: 0, scale: 1, duration: 0.28, ease: 'power2.out' });
        });
      });
    });
  }

  document.addEventListener('DOMContentLoaded', initAnimations);
  window.addEventListener('pagehide', function () {
    if (activeCtx) {
      activeCtx.revert();
      activeCtx = null;
    }
  });
})();

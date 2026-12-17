<template>
  <div class="min-h-svh bg-paper px-6 text-ink sm:px-12 lg:px-16">
    <header class="mx-auto flex max-w-7xl items-center justify-between border-b border-ink/15 py-6">
      <div class="flex items-center gap-2 text-2xl font-semibold tracking-tight">
        <img src="/mark.svg" alt="" width="34" height="34">
        RoomAI
      </div>
      <span class="flex items-center gap-2 text-sm text-ink/75">
        <span class="size-2 rounded-full bg-clay" />
        В разработке
      </span>
    </header>

    <main class="mx-auto grid min-h-[calc(100svh-83px)] max-w-7xl items-center gap-10 py-12 md:grid-cols-2">
      <div>
        <p class="mb-6 text-xs font-semibold tracking-[.15em] text-clay uppercase">
          Дизайн интерьера с ИИ
        </p>
        <h1 class="font-serif text-[clamp(2.4rem,11.8vw,5.75rem)] leading-[1.05] tracking-[-0.045em] md:text-[clamp(2.6rem,5.9vw,5.75rem)]">
          Ваша комната.<br>
          <em class="text-clay">Ваш бюджет.</em>
        </h1>
        <p class="mt-6 max-w-md text-base leading-relaxed text-ink/80 lg:text-lg">
          RoomAI подберёт мебель по фото комнаты, покажет будущий интерьер и составит смету со ссылками на товары.
        </p>

        <details class="group mt-8 max-w-md border-y border-ink/20 py-4">
          <summary class="flex cursor-pointer items-center justify-between gap-2 font-medium hover:text-clay">
            Как это будет работать?
            <svg class="size-5" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true">
              <path d="M2 10h16" />
              <path class="group-open:hidden" d="M10 2v16" />
            </svg>
          </summary>
          <ol class="mt-4 list-decimal space-y-2 pl-5 text-ink/80 marker:text-clay">
            <li>Вы загрузите фото, опишете пожелания и укажете бюджет в рублях.</li>
            <li>RoomAI подберёт товары из магазинов в пределах этой суммы.</li>
            <li>Вы получите визуализацию комнаты и список покупок с ценами.</li>
          </ol>
        </details>
      </div>

      <img class="w-full" src="/room.svg" width="640" height="600" alt="">
    </main>
  </div>
</template>

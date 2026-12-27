<script setup>
import { computed } from 'vue'
import MediaImage from './MediaImage.vue'
import { parseTableMarkdown } from '../lib/questionMedia.js'

const props = defineProps({
  images: { type: Array, default: () => [] },
  tables: { type: Array, default: () => [] },
})

const parsedTables = computed(() => props.tables.map((table) => {
  const markdown = typeof table === 'string' ? table : table?.markdown
  return parseTableMarkdown(markdown)
}))
</script>

<template>
  <div v-if="images.length || parsedTables.length" class="media-attachments">
    <div v-if="images.length" class="media-image-list">
      <MediaImage v-for="image in images" :key="image.id" :image="image" />
    </div>
    <div v-for="(table, index) in parsedTables" :key="index" class="table-attachment">
      <div v-if="table.isTable" class="table-scroll" tabindex="0">
        <table>
          <thead>
            <tr><th v-for="(cell, cellIndex) in table.headers" :key="cellIndex" scope="col">{{ cell }}</th></tr>
          </thead>
          <tbody>
            <tr v-for="(row, rowIndex) in table.rows" :key="rowIndex">
              <td v-for="(cell, cellIndex) in row" :key="cellIndex">{{ cell }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <pre v-else class="table-fallback">{{ table.fallback }}</pre>
    </div>
  </div>
</template>

<script lang="ts">
  // A command to run on the bench PC, with Copy. The page itself never runs anything there.
  import { copyText } from '../../lib/copy';

  let { text }: { text: string } = $props();
  let copied = $state(false);
  async function copy() {
    copied = await copyText(text);
    setTimeout(() => (copied = false), 2000);
  }
</script>

<div class="s-cmd"><pre>{text}</pre><button class="btn small" type="button" onclick={copy}>{copied ? 'Copied' : 'Copy'}</button></div>

"""The streaming sentence splitter the voice uses: chunks cut as they come, a short first sentence
so she starts speaking quickly, later ones between min_len and max_len."""


import re
import time
from typing import List, Set, Pattern


class StreamingSplitter:
    def __init__(
        self,
        max_len: int = 40,
        min_len: int = 5,
        first_min_len: int = 2,
    ):
        """max_len: past it any separator cuts a later sentence; min_len: an end character cuts past it;
        first_min_len: any separator cuts the first sentence at this length, keeping it short."""
        self.max_len = max_len
        self.min_len = min_len
        self.first_min_len = first_min_len
        self._init_chars()
        self._init_map()
        self._init_patterns()
        self._init_stream()

    def _init_chars(self) -> None:
        self.end_chars: Set[str] = {
            '。', '！', '？',
            '!', '?', '.',
            '\n', '\r',
        }

        self.end_chars.add('\uff61')   # ｡ half-width Japanese full stop (U+FF61)

        # Every sentence separator (end characters plus the rest). Japanese uses the full-width CJK
        # punctuation, so those code points and the half-width ones are added here.
        self.splitting_puncts: Set[str] = self.end_chars | {
            # full-width CJK punctuation (used by Japanese)
            '，', '、', '；', '：',
            '——', '—',
            # English
            ',', ';', ':',
            # Japanese / half-width katakana punctuation
            '\uff64',        # ､ half-width enumeration comma
            # other structural separators
            '=', '+', '/', '×', '÷',
            # Note: the name hyphen `·` (U+00B7) and the Japanese middle dot `・` (U+30FB) are *not*
            # separators: cutting there would break names. A tab separates too (newlines already end).
            '\t',
        }

    def _init_map(self) -> None:
        self.punct_map = {
            # ellipsis -> full stop (the final strength comes from the run merge)
            '…': '。',
            # closing pair -> full-width comma (keep the pause, drop the original mark)
            '）': '，', ')': ',',
            '】': '，', ']': ',',
            '》': '，', '>': ',',
            '\u300d': '，',   # 」 closing quote -> comma
            '\u300f': '，',   # 』
            '\u201c': '，',   # “ left double quotation mark
            '\u201d': '，',   # ” right double quotation mark
            '\u0022': ',',   # ASCII double quote
            # left single quote -> deleted (the right one, U+2019, is handled by _re_apostrophe)
            '\u2018': '',
            # opening pair -> deleted (a lead-in, no pause: (hello) must not become ,hello,)
            '（': '', '(': '',
            '【': '', '[': '',
            '《': '',
            '\u300c': '',    # 「 opening quote -> deleted
            '\u300e': '',    # 『
            # Japanese tilde -> comma (～さん, or a drawn-out vowel)
            '\u301c': '，',   # 〜
            '\uff5e': '，',   # ～ full-width wave (another code point)
            '→': '，', '←': '，',
            '↑': '，', '↓': '，',
        }

        # The full separator set (effective length skips these), punct_map's keys included as a guard.
        self._all_puncts_chars: Set[str] = set(self.splitting_puncts) | set(self.punct_map.keys())

    def _init_patterns(self) -> None:
        # longer separators (——) must match first, so longest first
        sorted_puncts: List[str] = sorted(list(self.splitting_puncts), key=len, reverse=True)
        escaped = [re.escape(p) for p in sorted_puncts]
        punct_alt = '|'.join(escaped)
        # splits the buffer into alternating text and punctuation blocks
        self._re_split: Pattern = re.compile(f"((?:{punct_alt})+)")
        # a whole run of separators (to keep only its first character)
        self._re_run: Pattern = re.compile(f"(?:{punct_alt})+")
        self._re_leading: Pattern = re.compile(f"^(?:{punct_alt})+")

        # apostrophe normalisation at output (U+2019 -> ASCII), idempotent so the buffer is untouched
        self._re_apostrophe: Pattern = re.compile(r"([a-zA-Z])\u2019([a-zA-Z])")

        # Abbreviation guard: the '.' inside a known abbreviation becomes a placeholder (U+2027), restored
        # by _postprocess; U+2027 is not a separator and hardly ever appears in normal text.
        self._ABBREV_PH: str = '\u2027'
        # Common English abbreviations, matched on word boundaries and case-sensitively (so mr / dr
        # used as plain words are safe); every '.' in a match becomes the placeholder.
        self._re_abbrev: Pattern = re.compile(
            r'\b(?:'
            r'Mr|Mrs|Ms|Mx|Dr|Prof|Sr|Jr|St|Ave|Blvd|Rd'
            r'|vs|etc|cf|Co|Corp|Inc|Ltd|Gov|Gen|Rev|Hon|Capt|Sgt|Lt'
            r'|a\.m|p\.m|A\.M|P\.M'
            r'|e\.g|i\.e|E\.g|I\.e'
            r'|U\.S\.A|U\.S|U\.K|E\.U|U\.N|N\.Y\.C|N\.Y|L\.A|D\.C'
            r'|Ph\.D|M\.D|B\.A|M\.A|B\.S|M\.S'
            r')\.'
        )
        # decimal numbers: 3.14 / $1.99 / v1.0, protected only when both sides are digits
        self._re_decimal: Pattern = re.compile(r'(\d)\.(\d)')

    def _init_stream(self) -> None:
        self._buffer: str = ""
        self._first_emitted: bool = False


    def reset(self) -> None:
        """Called before a new brain reply: clears the buffer and the first-sentence flag."""
        self._buffer = ""
        self._first_emitted = False

    def feed(self, text: str) -> List[str]:
        """Feed a chunk; returns the complete sentences it could cut."""
        if not text:
            return []
        self._buffer += text
        return self._drain(final=False)

    def flush(self) -> List[str]:
        """End of stream: force out whatever is still in the buffer."""
        return self._drain(final=True)

    @staticmethod
    def _char_width(ch: str) -> int:
        return 1 if ord(ch) < 128 else 2

    def _eff_len(self, s: str) -> int:
        """Effective length: width without punctuation (ASCII 1, other characters 2); the abbreviation
        placeholder does not count, it stands for a protected '.', not spoken text."""
        n = 0
        for ch in s:
            if ch in self._all_puncts_chars:
                continue
            if ch == self._ABBREV_PH:
                continue
            n += self._char_width(ch)
        return n

    def _is_terminator_block(self, block: str) -> bool:
        """A block holding any end character is final (a sentence-level pause)."""
        for ch in block:
            if ch in self.end_chars:
                return True
        return False

    def _preprocess(self, text: str) -> str:
        """Preprocess: abbreviation guard -> punct_map -> separator run merge -> leading strip. Idempotent."""
        if not text:
            return text
        text = self._re_abbrev.sub(
            lambda m: m.group(0).replace('.', self._ABBREV_PH), text,
        )
        text = self._re_decimal.sub(
            lambda m: m.group(1) + self._ABBREV_PH + m.group(2), text,
        )
        for k, v in self.punct_map.items():
            if k in text:
                text = text.replace(k, v)
        # 2. a run of separators keeps its first character (— is a two-character token, so —— becomes —)
        text = self._re_run.sub(lambda m: m.group(0)[0], text)
        # 3. before the first sentence, drop the leading punctuation and spaces (no text precedes them)
        if not self._first_emitted:
            text = text.lstrip()
            text = self._re_leading.sub('', text)
        return text

    def _postprocess(self, sent: str) -> str:
        """The final touch on an emitted sentence: restore abbreviation placeholders to '.' and normalise
apostrophes to ASCII."""
        if self._ABBREV_PH in sent:
            sent = sent.replace(self._ABBREV_PH, '.')
        return self._re_apostrophe.sub(r"\1'\2", sent)

    def _drain(self, final: bool) -> List[str]:
        if not self._buffer:
            return []
        self._buffer = self._preprocess(self._buffer)
        if not self._buffer:
            return []

        segments = self._re_split.split(self._buffer)
        out: List[str] = []
        cur = ""

        for seg in segments:
            if not seg:
                continue
            is_punct_block = seg[0] in self.splitting_puncts
            if is_punct_block:
                cur += seg
                eff = self._eff_len(cur)
                is_first = not self._first_emitted
                if is_first:
                    # first sentence: any separator (a comma included) cuts once first_min_len is passed
                    thr = self.first_min_len
                elif self._is_terminator_block(seg):
                    # later sentence at an end character: min_len is enough
                    thr = self.min_len
                else:
                    # later sentence at a soft separator: wait for max_len
                    thr = self.max_len
                if eff >= thr:
                    sent = self._postprocess(cur.strip())
                    if sent:
                        out.append(sent)
                    cur = ""
                    self._first_emitted = True
            else:
                cur += seg

        if final and cur:
            stripped = cur.strip()
            if self._eff_len(stripped) > 0:
                sent = self._postprocess(stripped)
                if sent:
                    out.append(sent)
            cur = ""

        self._buffer = cur
        return out


if __name__ == "__main__":
    def demo(label: str, chunks: List[str]):
        print(f"\n=== {label} ===")
        sp = StreamingSplitter()
        for i, c in enumerate(chunks):
            outs = sp.feed(c)
            print(f"  feed[{i}]({c!r}) -> {outs}")
        outs = sp.flush()
        print(f"  flush()        -> {outs}")

    demo("single characters: Hello, the weather is really nice. Truly.",
         list("Hello, the weather is really nice. Truly."))

    demo("big chunk: long sentence + comma + full stop",
         ["This sentence is short, ", "but the next one will be long, and it is here to test the cut at a comma, ",
          "when the sentence grows past the length we set: does the splitter cut it in the right place? It should."])

    demo("a run of symbols: Wow!!! Really???",
         ["Wow!!!", "Really???"])

    demo("leading punctuation: .?! This is one",
         [".?!", "This is one, ", "and another."])

    demo("ellipsis: I... I don't know......",
         ["I...", "I don't know......"])

    demo("quotes and brackets: She said \u201chello\u201d. (quietly)",
         ["She said \u201chello\u201d.", " (quietly) He left."])

    demo("English apostrophe: I\u2019m fine.",
         ["I\u2019m fine.", " Don\u2019t worry about it."])

    demo("very short first sentence: Oh.",
         ["Oh", ". Fine."])

    demo("English abbreviation Mr./Dr.",
         ["I met Mr. ", "Smith and Dr. Jones today."])

    demo("Latin abbreviations e.g. / i.e.",
         ["For example, e.g. apples, ", "pears, etc. And i.e. it is good."])

    demo("U.S. / a.m.",
         ["The U.S. meeting is at 9 a.m. today. ", "Be there on time."])

    demo("decimals 3.14 / v1.0",
         ["Pi is 3.14 and version is v1.0. ", "It's very precise."])

    demo("cut between Mr and . across chunks",
         ["Please call Mr", ". Smith about the report."])


# Carry text across a forced utterance split.
CARRY_MAX_CHARS = 2000


def note_force_commit(carry: str, committed_text: str, protected: bool, max_chars: int = CARRY_MAX_CHARS) -> str:
    """The new carry after a force commit of ``committed_text``: nothing when the turn is ``protected``
    (its text is durable), otherwise the accumulated carry, bounded to ``max_chars``."""
    text = (committed_text or "").strip()
    carry = (carry or "").strip()
    if not text or protected:
        return carry
    merged = (carry + " " + text).strip() if carry else text
    if len(merged) > max_chars:
        merged = merged[-max_chars:]
    return merged


def with_carry(carry: str, text: str) -> str:
    """Prefix the carried text to ``text`` for the message sent to the brain."""
    carry = (carry or "").strip()
    if not carry:
        return text
    if not (text or "").strip():
        return carry
    return carry + " " + text


# Epoch milliseconds, the one clock the dialog's timestamps use.
def _now_ms() -> int:
    return int(time.time() * 1000)

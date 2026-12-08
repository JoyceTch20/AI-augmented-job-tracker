from careerpilot.builder.domain.content import CvContent, LetterContent
from careerpilot.builder.infrastructure.render import render_cv, render_letter


class LatexRenderer:
    def cv(self, content: CvContent) -> str:
        return render_cv(content)

    def letter(self, content: LetterContent) -> str:
        return render_letter(content)

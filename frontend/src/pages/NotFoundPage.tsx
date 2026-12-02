// Заглушка 404.

import { Link } from "react-router-dom";

/** Страница «не найдено». */
export function NotFoundPage() {
  return (
    <div className="empty-state large">
      <strong>Страница не найдена</strong>
      <span>Возможно, ссылка устарела.</span>
      <Link className="btn btn-primary" to="/">
        На главную
      </Link>
    </div>
  );
}

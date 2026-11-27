import { useTranslations } from "next-intl";

export default function CartPage() {
  const t = useTranslations("cart");
  return <h1>{t("title")}</h1>;
}

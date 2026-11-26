// Simple section entry pages (no nested menus): correspondence redirects to its first allowed list; administration is a card grid.
import { can, canAny } from "../core/session.js";
import { h, icon, loading } from "../core/ui.js";
import { ADMIN_PAGES } from "../app.js";

export async function letters() {
  // registry staff start at the incoming register; everyone else at their own box
  const target = canAny("letters.incoming.create") ? "/letters/incoming" : "/letters/mine";
  setTimeout(() => location.replace("#" + target), 0);
  return loading();
}

const ADMIN_TEXT = {
  "/users": "حسابات الدخول، تفعيلها وإيقافها، كلمات المرور والجلسات",
  "/roles": "الأدوار التقنية وما تسمح به كل منها",
  "/workflows": "مراحل كل نوع طلب ومن المسؤول عن كل مرحلة",
  "/audit": "سجل كل العمليات الحساسة والأحداث الأمنية",
  "/settings": "الشعار، مستويات السرية، أنواع المستندات، الترقيم، الغلاف",
  "/integrations": "مفاتيح الربط مع الأنظمة الأخرى والأحداث",
  "/backups": "إنشاء نسخ احتياطية مشفرة والتحقق منها",
  "/health": "حالة قاعدة البيانات والتخزين والمهام الدورية",
};

export async function admin() {
  const pages = ADMIN_PAGES.filter(([href, , perms]) => href !== "/admin" && (!perms || canAny(...perms)));
  return h("div", null,
    h("div", { class: "page-head" }, h("div", { class: "grow" }, h("h1", null, "الإدارة"), h("div", { class: "sub" }, "إعدادات المنظومة وصلاحياتها — اختر ما تريد إدارته"))),
    h("div", { class: "hub" }, pages.map(([href, label, , ic]) => h("a", { href: "#" + href }, h("span", { class: "qi" }, icon(ic)),
      h("div", null, h("b", null, label), h("span", null, ADMIN_TEXT[href] || ""))))),
    can("org.view") ? null : null);
}

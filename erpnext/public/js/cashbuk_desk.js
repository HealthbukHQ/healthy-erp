// CashBuk: keep the dock app logo inert for facility users (it opens the platform apps screen otherwise).
(function () {
	function is_facility_user() {
		return !!(window.frappe && frappe.boot && frappe.boot.healthbuk_is_facility_user);
	}

	function lock_app_logo() {
		if (!is_facility_user()) return;
		document.querySelectorAll(".dock-logo .shell-header").forEach((logo) => {
			logo.classList.add("cashbuk-logo-noop");
			logo.removeAttribute("href");
			logo.setAttribute("aria-disabled", "true");
			logo.setAttribute("tabindex", "-1");
		});
	}

	function redirect_desk_home() {
		if (!is_facility_user()) return;
		const route = frappe.get_route ? frappe.get_route() : [];
		if (route && route.length) return;
		const target = frappe.boot.healthbuk_dashboard_route;
		if (!target) return;
		if (window.location.pathname.replace(/\/+$/, "") !== "/desk") return;
		frappe.route_flags.replace_route = true;
		frappe.set_route(target);
	}

	document.addEventListener(
		"click",
		function (event) {
			if (!is_facility_user()) return;
			const target =
				event.target instanceof Element
					? event.target.closest(".dock-logo .shell-header")
					: null;
			if (!target) return;
			event.preventDefault();
			event.stopImmediatePropagation();
		},
		true
	);

	function bind() {
		if (!window.frappe || !frappe.router || frappe.router.__cashbuk_desk_bound) return;
		frappe.router.__cashbuk_desk_bound = true;
		frappe.router.on("change", function () {
			redirect_desk_home();
			lock_app_logo();
		});
		lock_app_logo();
		let tries = 0;
		const timer = setInterval(function () {
			lock_app_logo();
			if (document.querySelector(".dock-logo .shell-header") || ++tries >= 50) {
				clearInterval(timer);
			}
		}, 100);
	}

	if (window.$) {
		$(document).on("startup", bind);
		$(document).on("app_ready", function () {
			redirect_desk_home();
			lock_app_logo();
		});
	}
	if (document.readyState === "loading") {
		document.addEventListener("DOMContentLoaded", bind);
	} else {
		bind();
	}
})();

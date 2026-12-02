import {
  BarChart3,
  Boxes,
  Building2,
  ClipboardList,
  CreditCard,
  GitBranch,
  LayoutDashboard,
  Package,
  ShieldCheck,
  ShoppingBag,
  ShoppingCart,
  Truck,
  Users,
} from 'lucide-react';

export const SAAS_TAB_META = [
  { id: 'overview', label: 'Business Overview', group: 'Overview', icon: LayoutDashboard },
  { id: 'analytics', label: 'Analytics & Exports', group: 'Overview', icon: BarChart3 },
  { id: 'pos', label: 'Point of Sale', group: 'Operations', icon: ShoppingCart },
  { id: 'orders', label: 'Marketplace Orders', group: 'Operations', icon: ClipboardList },
  { id: 'purchasing', label: 'Suppliers & Purchasing', group: 'Operations', icon: Truck },
  { id: 'customers', label: 'Customers CRM', group: 'Operations', icon: Users },
  { id: 'catalog', label: 'Product Catalog', group: 'Inventory', icon: Package },
  { id: 'inventory', label: 'Stock & Serials', group: 'Inventory', icon: Boxes },
  { id: 'marketplace', label: 'Marketplace Listings', group: 'Channels', icon: ShoppingBag },
  { id: 'payments', label: 'Seller Settlements', group: 'Channels', icon: CreditCard },
  { id: 'mall-leases', label: 'Mall Leases', group: 'Channels', icon: Building2 },
  { id: 'branches', label: 'Branches', group: 'Organization', icon: GitBranch },
  { id: 'staff', label: 'Team & Roles', group: 'Organization', icon: ShieldCheck },
] as const;

export type SaasTabKey = (typeof SAAS_TAB_META)[number]['id'];
